"""用固定版本的 Wave Collector 源码和配套 SDK 构建两个 Windows x64 采集进程。"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def prepare_sources(collector, stage):
    # 两个采集入口共用适配器，只在临时副本上应用补丁，不改 Wave Collector 工作树。
    src = stage / 'native' / 'src'
    shutil.copytree(collector / 'native' / 'src', src)
    # Windows Git 可将补丁转换为 CRLF。按 LF 交给 git apply，避免空白上下文行损坏。
    patch = (ROOT / 'collector-block-size.patch').read_bytes().replace(b'\r\n', b'\n')
    subprocess.run(['git', 'apply', '--ignore-space-change', '-'], cwd=stage, input=patch, check=True)
    return src


def build(collector, target):
    sdk = collector / 'vendor' / 'hantek'
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        src = prepare_sources(collector, stage)
        builds = {'zv_capture.exe': ROOT / 'capture.cpp', 'zw_acq.exe': src / 'main.cpp'}
        for name, source in builds.items():
            subprocess.run([
                'cl', '/nologo', '/std:c++20', '/EHsc', '/utf-8', '/MT', '/O2',
                '/DWIN32_LEAN_AND_MEAN', '/DNOMINMAX', '/D_CRT_SECURE_NO_WARNINGS',
                '/I'+str(src), '/I'+str(sdk / 'include'), str(source), '/link', '/MACHINE:X64',
                str(sdk / 'lib/x64/HTHardDll.lib'), str(sdk / 'lib/x64/HTSoftDll.lib'), '/OUT:'+name,
            ], cwd=stage, check=True)
        for name in ('HTHardDll', 'HTSoftDll', 'HTDisplayDll', 'MeasDll'):
            shutil.copy2(sdk / 'dll/x64' / (name+'.dll'), target)
        for name in builds:
            shutil.copy2(stage / name, target)


if __name__ == '__main__':
    if os.name != 'nt':
        raise SystemExit('HT6004BX 采集组件需要 Windows x64 MSVC')
    root = Path(os.environ['ZEBO_COLLECTOR_ROOT']).resolve(strict=True)
    destination = (Path(sys.argv[1]) if len(sys.argv) > 1 else
                   ROOT.parent / 'src/zhuru_wave_backend/services/hantek')
    build(root, destination)
