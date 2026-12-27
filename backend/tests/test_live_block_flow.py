"""从实机采集进程的字节流到检测、录制和二次导入。"""
import subprocess
import sys
import time
from base64 import b64decode
from queue import Queue
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_monitor_phase_one import post
from test_recording_playback import finished

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services import acquisition
from zhuru_wave_backend.services.raw_signal_simulation import generate


def driver(monkeypatch):
    # 仅替换 USB 子进程。测试按需写入整次独立触发，真实管道、解析器和采集线程仍工作。
    started = Queue()

    def spawn(args, **kwargs):
        echo = ('import sys\nwhile data := sys.stdin.buffer.read1(65536):\n'
                '    sys.stdout.buffer.write(data)\n    sys.stdout.buffer.flush()')
        proc = subprocess.Popen([sys.executable, '-I', '-c', echo], **kwargs)
        started.put((args, proc))
        return proc

    monkeypatch.setattr(acquisition, 'WINDOWS', True)
    monkeypatch.setattr(acquisition, 'subprocess', SimpleNamespace(
        Popen=spawn, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL))
    # 打开会话时先返回等待状态。之后由测试驱动每一块，避免将测试调度时间算成离线。
    take = acquisition.Acquisition.take
    first = iter([0])
    monkeypatch.setattr(acquisition.Acquisition, 'take', lambda r: take(r, next(first, 5)))
    return started


@pytest.mark.parametrize('size', [4096, 8192])
def test_live_three_channels_record_and_redetect(monkeypatch, size):
    started = driver(monkeypatch)
    # 固定每次触发的接收时刻，保证慢速 CI 上也不会误触发 500 ms 掉线。
    received = time.monotonic()
    monkeypatch.setattr(acquisition, 'time', SimpleNamespace(monotonic=lambda: received))
    # 每秒 10 次独立触发，物理通道为 BEAM、TTLB、SCAN。第三秒起基线下移。
    data = generate('normal', 42, 2, 40000)
    starts = np.arange(41) * size % 40000
    blocks = np.zeros((len(starts), size, 3), dtype='<f4')
    for block, offset in zip(blocks, starts):
        block[:, 0] = data[offset:offset+size, 2]
        block[:, 2] = data[offset:offset+size, 1]
    blocks[20:, :, 0] -= .2
    blocks[:, 0, 1] = .2
    with TestClient(create_app()) as client:
        dev = post(client, 'users/setup', password='block-length-test')['admin_token']
        source = dict(kind='hantek', scan_channel='X2', beam_channel='X1', ttlb_channel='Y1', capture_window_ms=2000)
        if size == 4096:
            source['device_block_size'] = size
        saved = post(client, 'video/source/save', admin_token=dev, source=source)['source']
        assert saved['device_block_size'] == size and saved['device_rate'] == 1250000
        post(client, 'waveform/profile/save', admin_token=dev, profile={})
        live = post(client, 'waveform/open', detecting=True)['session_id']
        args, proc = started.get(timeout=5)
        assert args[1:] == ['7', '1250000', '8', '8', '8', '8', str(size)]
        key = post(client, 'recordings/start', admin_token=dev, session_id=live, pre=False)['id']
        decisions = []
        start = time.monotonic()
        for seq, block in enumerate(blocks):
            received = start + seq/10
            header = acquisition.HEADER.pack(b'ZVB1', 1, 7, size, seq, seq*size, 1000+100*seq, 1250000)
            proc.stdin.write(header + block.tobytes())
            proc.stdin.flush()
            packet = post(client, 'video/next', session_id=live)
            result = packet['result']
            assert result['acquisition']['sequence'] == seq
            assert result['acquisition']['quality'] == 'ACQUISITION_CONTINUITY_UNVERIFIED'
            assert result['signal']['samples'] == size and result['signal']['valid'] == size-1
            assert result['status'] == result['raw_check']['status']
            decisions.extend(w['status'] for w in result['raw_check']['windows'])
            if seq == 1:
                # 显示应保留全部门控后的 XY 点，触发首点断开。
                path = b64decode(packet['display']['batches'][-1]['paths'][0])
                xy = block[1:, [2, 0]].tobytes()
                assert path[:len(xy)] == xy and path[len(xy):] == bytes([0]) + bytes([1]) * (size-2)
                preview = post(client, 'recordings/preview', admin_token=dev, session_id=live)
                assert preview['frames'] == size
                assert b64decode(preview['values']) == block.tobytes()
        assert decisions == ['WARMUP', 'OK', 'WARMUP', 'NG']
        assert result['status'] == 'NG'
        post(client, 'recordings/stop', admin_token=dev, id=key)
        state = finished(client.app.state.recorder)
        assert state['state'] == 'complete' and state['blocks'] == 41 and not state['gaps']
        post(client, 'video/stop', admin_token=dev, session_id=live)
        assert proc.poll() is not None
        rec = post(client, 'recordings/open', admin_token=dev, id=key)
        assert rec['indexed'] and rec['frames'] == 41*size
        view = post(client, 'recordings/view', admin_token=dev, handle=rec['handle'],
                    start=0, count=2*size, mode='split', channels=['X1', 'Y1', 'X2'])
        assert view['triggers'] == 2
        assert b64decode(view['display']['values']) == blocks[:2].tobytes()

        manifest = client.app.state.playback.folder() / key / 'metadata.json'
        post(client, 'video/source/save', admin_token=dev, source={'kind': 'csv'},
             csv_path=str(manifest), recording_part='*')
        replay = post(client, 'waveform/open', detecting=True)
        row = replay['frame']
        replayed = []
        assert row['display']['batches'][0]['paths']
        while not row['ended']:
            replayed.extend(w['status'] for w in row['result']['raw_check']['windows'])
            row = post(client, 'video/next', session_id=replay['session_id'])
        assert replayed == decisions
