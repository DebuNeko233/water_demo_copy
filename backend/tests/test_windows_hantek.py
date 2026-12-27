"""在隔离目录中运行交付的 Windows x64 采集程序，不加载厂商 DLL 或访问 USB。"""
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess

import numpy as np
import pytest

from zhuru_wave_backend.services.acquisition import DRIVER, decode


@pytest.fixture(scope="module")
def workers(tmp_path_factory):
    if os.name != "nt":
        pytest.skip("Windows x64 only")
    compiler = shutil.which("gcc") or shutil.which("clang")
    if not compiler:
        pytest.skip("需要 Windows x64 GCC 或 Clang 编译测试 SDK")
    root = tmp_path_factory.mktemp("ht6004bx")
    src = Path(__file__).with_name("fixtures") / "ht6004bx.c"
    subprocess.run([compiler, "-shared", "-m64", str(src), "-o", "HTHardDll.dll"],
                   cwd=root, check=True)
    for exe in (DRIVER, DRIVER.with_name("zw_acq.exe")):
        shutil.copyfile(exe, root / exe.name)
    return root


@pytest.mark.parametrize("size", [4096, 8192])
def test_windows_capture_and_short_read(workers, size):
    # 保持监控进程的 stdin 打开，直到第四次触发因短读失败。
    r, w = os.pipe()
    with os.fdopen(r, "rb") as reader, os.fdopen(w, "wb"):
        proc = subprocess.run([workers / DRIVER.name, "7", "1250000", "8", "8", "8", "8", str(size)],
                              cwd=workers, stdin=reader, capture_output=True, timeout=10,
                              env={**os.environ, "ZV_TEST_SHORT": "1"})
    assert proc.returncode == 1
    pipe = BytesIO(proc.stdout)
    for seq in range(3):
        chunk = decode(pipe, 7, size)
        assert (chunk.sequence, chunk.start, chunk.rate) == (seq, seq * size, 1250000)
        assert chunk.samples[-1, 2] == pytest.approx((seq + 1 + (32 if size == 8192 else 0)) * 8 / 255)
    assert pipe.read() == b""


@pytest.mark.parametrize("size", [4096, 8192])
def test_windows_independent_recording(workers, tmp_path, size):
    cmd = [workers / "zw_acq.exe", "--mode", "record", "--source", "hantek",
           "--mask", "7", "--output", tmp_path, "--max-seconds", "1"]
    if size == 4096:  # 同时覆盖未传参数时的默认档。
        cmd.extend(["--block-size", "4096"])
    proc = subprocess.run(cmd, cwd=workers, stdin=subprocess.DEVNULL, capture_output=True,
                          check=True, timeout=15)
    events = [json.loads(line) for line in proc.stdout.splitlines()]
    assert any(e["type"] == "preview" and e["frames"] == size for e in events)
    meta = next(tmp_path.glob("record_*/metadata.json"))
    info = json.loads(meta.read_bytes())
    assert info["requested_block_size"] == info["actual_block_size"] == size
    assert info["actual_rate_hz"] == 1250000
    assert info["total_frames"] == info["blocks"] * size > size
    index = np.fromfile(meta.with_name("capture_index.bin"), dtype="<u8", offset=8).reshape(-1, 3)
    np.testing.assert_array_equal(index[:, 0], np.arange(info["blocks"]) * size)
    assert (index[:, 1] == size).all()
