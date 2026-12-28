"""原始触发不随辅助观察帧一起降频，观察指标保持原计算结果。"""
from types import SimpleNamespace
import time

import cv2
import numpy as np
import pytest

from zhuru_wave_backend.services import acquisition, live_wave_capture, video_stream
from zhuru_wave_backend.services.acquisition import Chunk
from zhuru_wave_backend.services.live_wave_capture import LiveWaveCapture
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.video_stream import PythonVideoStream, WaveVideoOpenInput
from zhuru_wave_backend.services.waveform_detection import WaveSettings, symmetry_score
from zhuru_wave_backend.services.waveform_roles import PROFILE_BINS, _bins


@pytest.mark.parametrize('outer', [False, True])
def test_profile_bins_preserve_array_split_quantiles(outer):
    rng = np.random.default_rng(3407)
    for n in (0, 7, 16, 31, 128, 333, 2047):
        values = rng.integers(0, 2048, n).astype(float)
        values[::5] = np.nan
        values[::17] = -np.inf
        expected = []
        for part in np.array_split(values, PROFILE_BINS):
            finite = part[np.isfinite(part)]
            expected.append(float(np.quantile(finite, .9 if outer else .5)) if finite.size else None)
        assert _bins(values, outer) == expected


def test_symmetry_matches_precise_distance_transform():
    rng = np.random.default_rng(42)
    for radius in (0, 1, 3, 5, 8, 12, 13):
        # 原始栅格上的非连续切片，包含边界点和半径恰好相等的点。
        left, right = ((rng.random((120, 155)) < .001)[:, 2:-2] for _ in range(2))
        left[0, 0] = right[0, radius] = True
        a, b = (cv2.distanceTransform((~mask).astype('u1'), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
                for mask in (left, right))
        expected = ((a[right] <= radius).mean() + (b[left] <= radius).mean()) / 2
        assert symmetry_score(left, np.fliplr(right), radius/120) == expected


def test_catch_up_keeps_every_trigger_and_display_batch(monkeypatch):
    # 模拟有积压的五个触发。即使仍有积压，100 ms 后也需刷新一次辅助帧。
    now = 10.
    clock = SimpleNamespace(monotonic=lambda: now, perf_counter=time.perf_counter)
    for module in (live_wave_capture, acquisition, video_stream):
        monkeypatch.setattr(module, 'time', clock)
    source = VideoSourceSettings(kind='hantek', ttlb_channel='X2')
    cap = LiveWaveCapture(source, start=False)
    stream = PythonVideoStream()
    monkeypatch.setattr(stream, '_live_loop', lambda sid: None)
    n = 8192
    for i in range(5):
        samples = np.zeros((n, 3), dtype='<f4')
        samples[:, 0] = np.linspace(-1, 1, n)
        samples[:, 1] = i/8
        samples[:i, 2] = .2
        cap.reader.publish(Chunk(i, i*n, 1250000, samples, i*40, now - .16 + i*.04))
    try:
        session = stream._open_capture(WaveVideoOpenInput(detecting=True), source, None, WaveSettings(), cap)
        first = session['frame']['result']['signal']
        assert first['geometry_updated']
        for i in range(1, 5):
            now += .04
            row = stream._next_locked(with_preview=False)['result']
            signal = row['signal']
            assert signal['geometry_updated'] is (i >= 3)
            assert signal['geometry_start'] == (i*n if i >= 3 else 0)
            assert signal['start_index'] == i*n and signal['samples'] == n
            assert signal['valid'] == n-i and signal['mean_beam'] == i/8
            assert signal['host_first_ms'] == i*40
            assert stream._sample_stream.expected == (i+1)*n
        assert len(cap.pipeline.points.blocks) == 5
        assert len(stream._display.visible) == 5
        assert cap.reader.stats()['dropped'] == 0
        cap.accept(None, cap.reader.stats())
        assert not cap.calibration_chunks
        cap.accept(Chunk(0, 0, 1250000, samples, 170, now+.01), cap.reader.stats())
        assert cap.summary['geometry_updated'] and len(cap.pipeline.points.blocks) == 1
    finally:
        stream.close()


def test_hardware_stall_catches_up_without_cutting_the_regular_detection_window(monkeypatch):
    # 模拟归档期间消费线程暂停约 1.3 秒，采集仍在继续送入独立触发。
    now = 20.
    clock = SimpleNamespace(monotonic=lambda: now, perf_counter=time.perf_counter)
    for module in (live_wave_capture, acquisition, video_stream):
        monkeypatch.setattr(module, 'time', clock)
    source = VideoSourceSettings(kind='hantek', ttlb_channel='X2')
    cap = LiveWaveCapture(source, start=False)
    stream = PythonVideoStream()
    monkeypatch.setattr(stream, '_live_loop', lambda sid: None)
    n = 8192
    samples = np.zeros((n, 3), dtype='<f4')
    samples[:, 0] = np.linspace(-1, 1, n)
    for i in range(101):
        cap.reader.publish(Chunk(i, i*n, 1250000, samples, i*13, now - (100-i)*.013))
    try:
        opened = stream._open_capture(WaveVideoOpenInput(detecting=True), source, None, WaveSettings(), cap)
        assert opened['frame']['result']['acquisition']['sequence'] == 0
        windows = []
        for i in range(1, 101):
            packet = stream._next_locked(with_preview=False)
            row = packet['result']
            assert row['acquisition']['sequence'] == i and row['acquisition']['gaps'] == 0
            assert stream._sample_stream.expected == (i+1)*n
            windows.extend(row['raw_check']['windows'])
        whole, = windows
        assert whole['first_sample'] == 0 and whole['end_sample'] == 77*n
        assert whole['phase'] == 'standby'
        assert cap.reader.stats()['queued'] == cap.reader.stats()['dropped'] == 0
    finally:
        stream.close()
