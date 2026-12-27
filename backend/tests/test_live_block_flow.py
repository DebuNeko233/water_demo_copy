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
    return started


@pytest.mark.parametrize('size', [4096, 8192])
def test_live_three_channels_record_and_redetect(monkeypatch, size):
    started = driver(monkeypatch)
    # 打开会话时先返回等待状态。之后由测试驱动每一块，避免将测试调度时间算成离线。
    take = acquisition.Acquisition.take
    first = iter([0])
    monkeypatch.setattr(acquisition.Acquisition, 'take', lambda r: take(r, next(first, 5)))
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
        alarm = post(client, 'waveform/alarm', session_id=live, after=0)
        assert alarm['id'] == packet['alarm_id']
        assert '基线下移' in alarm['titles'] and 7 in alarm['regions']
        assert alarm['clock'] and alarm['display']['batches']
        assert alarm['display']['end'] == alarm['display']['batches'][-1]['stop']
        assert post(client, 'waveform/alarm', session_id=live, after=alarm['id']) is None
        assert post(client, 'waveform/acquisition/status', session_id=live)['alarm_id'] == alarm['id']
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


@pytest.mark.parametrize('size, count', [(8192, 755), (4096, 1285)])
def test_paced_capture_recording_integrity(monkeypatch, tmp_path, capsys, size, count):
    """按台架触发频率推送 10 秒。检测负载与机器有关，单独报告，逐点验证写盘。"""
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor

    from zhuru_wave_backend.services.playback import PlaybackLibrary
    from zhuru_wave_backend.services.recording_hub import RecordingHub
    from zhuru_wave_backend.services.video_source import VideoSourceSettings
    from zhuru_wave_backend.services.video_stream import (
        PythonVideoStream, VideoNextInput, WaveSettings, WaveVideoOpenInput,
    )

    # 用模拟曲线的上行段构造约 26% 低电平门控，后半段下移基线。各触发独立。
    signal = generate('normal', 42, 2, 40000)
    blocks = np.empty((count, size, 3), dtype='<f4')
    for i, block in enumerate(blocks):
        pos = i * size + np.arange(size)
        cycle, phase = np.divmod(pos, 776)
        indices = (cycle * 400 + np.minimum(phase, 399)) % 40000
        block[:, 0] = signal[indices, 2] - (.2 if 2*i >= count else 0.)
        block[:, 1] = np.where(phase < 200, .05, 1.99)
        block[:, 2] = signal[indices, 1]

    started = driver(monkeypatch)
    hub = RecordingHub(tmp_path)
    stream = PythonVideoStream(recorder=hub)
    source = VideoSourceSettings(kind='hantek', scan_channel='X2', beam_channel='X1',
                                 ttlb_channel='Y1', device_block_size=size)
    states = Counter()
    shown = 0
    try:
        session = stream.open(WaveVideoOpenInput(detecting=True), source, None, WaveSettings())
        sid = session['session_id']
        req = VideoNextInput(session_id=sid)
        _, proc = started.get(timeout=5)
        key = stream.start_recording(sid, False)['id']
        begin = time.monotonic()

        def send():
            for i, block in enumerate(blocks):
                offset = 10 * i / count
                time.sleep(max(0., begin + offset - time.monotonic()))
                header = acquisition.HEADER.pack(b'ZVB1', 1, 7, size, i, i*size,
                                                 1000 + round(offset*1000), 1250000)
                proc.stdin.write(header + block.tobytes())
                proc.stdin.flush()

        with ThreadPoolExecutor(max_workers=1) as worker:
            sender = worker.submit(send)
            while True:
                tick = time.monotonic()
                packet = stream.next(req)
                shown += bool(packet.get('display', {}).get('batches'))
                states[packet['result']['status']] += 1
                health = stream.acquisition_status(sid)
                # 使用实际接收队列的 250 ms 等待。最后一块可能过期，不能靠显示帧编号决定何时停录。
                if health['received_blocks'] == count and not health['queued']:
                    break
                assert tick - begin < 30 and not health['failed']
                time.sleep(max(0., tick + 1/30 - time.monotonic()))
            sender.result(timeout=5)
        elapsed = time.monotonic() - begin
        hub.stop(key)
        saved = finished(hub)
        with capsys.disabled():
            print(f"\nHT6004BX paced size={size} elapsed={elapsed:.2f}s "
                  f"received={health['received_blocks']} recorded={saved['blocks']} "
                  f"queue_peak={health['queue_peak']} full={health['dropped_full']} "
                  f"expired={health['dropped_expired']} displays={shown} states={dict(states)}",
                  flush=True)
        assert shown and health['received_blocks'] == count and not health['restarts']
        assert health['dropped'] == health['dropped_expired'] + health['dropped_full']
        assert saved['state'] == 'complete' and saved['blocks'] == count and not saved['gaps']
        library = PlaybackLibrary(tmp_path)
        info = library.open(key, None)
        assert info['indexed'] and info['frames'] == count * size
        for i in range(0, count, 32):
            chunk = library.read(info['handle'], i*size, 32*size)[0]
            np.testing.assert_array_equal(chunk, blocks[i:i+32].reshape(-1, 3))
    finally:
        stream.close()
        hub.shutdown()
