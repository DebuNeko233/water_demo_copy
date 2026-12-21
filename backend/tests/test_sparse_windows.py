"""独立触发按主机时间扩窗，确认和归档只消费完整的非重叠窗口。"""

import time
from types import SimpleNamespace

import numpy as np
import pytest
from test_monitor_phase_one import LAYOUT

from sample_backend.services.acquisition import Chunk
from sample_backend.services.incident_store import IncidentStore
from sample_backend.services.live_wave_capture import LiveWaveCapture
from sample_backend.services.raw_signal_simulation import generate
from sample_backend.services.sample_check import stream
from sample_backend.services.sample_check.settings import SampleSettings
from sample_backend.services.video_source import VideoSourceSettings
from sample_backend.services.video_stream import PythonVideoStream
from sample_backend.services.waveform_detection import WaveformDetector
from sample_backend.services.waveform_profile import WaveProfile


@pytest.mark.parametrize('interval_ms', [200, 250])
def test_live_sparse_alarm_archived_once(tmp_path, interval_ms):
    store = IncidentStore(tmp_path / 'incidents')
    video = PythonVideoStream(incidents=store)
    cfg = WaveProfile(layout=LAYOUT).settings
    src = VideoSourceSettings(kind='hantek', scan_channel='Y1', beam_channel='X1', ttlb_channel='X2')
    cap = LiveWaveCapture(src, start=False)
    cap.trace_enabled = False
    video._source_kind = 'hantek'
    video._live_started = time.monotonic()
    video._cap = cap
    video._detector = WaveformDetector(LAYOUT, cfg)
    video._sample_stream = stream.SampleStream(cfg.raw_check)
    data = generate('normal', 42, 11, 10000)
    data[40000:, 2] -= .2
    samples = np.column_stack((data[:, 2], data[:, 1], np.zeros(len(data)))).astype('<f4')

    def step(i):
        length = 10 * interval_ms
        start = i * length
        chunk = Chunk(i, start, 10000, samples[start:start + length], i * interval_ms, time.monotonic())
        cap.accept(chunk, cap.reader.stats())
        return video._next_locked(with_preview=False, received=True)['result']

    try:
        count = 10000 // interval_ms
        results = [step(i) for i in range(count + 1)]
        windows = [w for r in results for w in r['raw_check']['windows']]
        assert [(w['start'], w['stop']) for w in windows] == [(i, i+2) for i in range(0, 10, 2)]
        assert [w['status'] for w in windows] == ['WARMUP', 'OK', 'WARMUP', 'NG', 'NG']
        assert windows[-1]['abnormal_run_s'] == 2
        assert step(count + 2)['reason'] == 'ACQUISITION_GAP'
        assert step(count + 3)['status'] == 'WARMUP'
        store.jobs.join()
        event, = store.page(None, 5)['rows']
        assert event['outcome'] == 'interrupted' and event['evidence'] == 'complete'
        view = store.view(event['id'], 0, 20000, 'split', 20)
        assert view['sample'] == 60020 and view['count'] == 20000
        np.testing.assert_allclose([view['scan'], view['beam']], data[60020, 1:])
        assert not store.failed
    finally:
        video.close()
        store.shutdown()


def indexed(monkeypatch, seconds, qualities, *, hit=False):
    """固定单秒工况，隔离测试组窗策略。每个触发代表独立的 100 个采样点。"""
    stamps = [i * 1000 + ms for i, offsets in enumerate(seconds) for ms in offsets]
    stamps.append(1000 * len(seconds))
    triggers = [(i * 100, 100, t) for i, t in enumerate(stamps)]
    x = np.repeat(np.array(stamps) // 1000, 100)
    block = SimpleNamespace(start=0, samples=x, triggers=triggers)
    pipe = SimpleNamespace(rate=10000, limits=None, base=0, hi=len(x), blocks=lambda *_: [block],
                           gated=lambda _: (x, x, x >= 0))

    def evaluate(blocks, *_):
        assert all(len(scan) == 100 for scan, _, _ in blocks)
        quality, = {qualities[scan[0]] for scan, _, _ in blocks}
        stats = dict(quality=quality, hit=hit, height=1., base=0., scan_span=2., spread98=1.)
        if quality == 'top_clipped':
            sparse = len(blocks) < 16
            stats.update(sparse=sparse, hit=None if sparse else True)
        elif quality == 'flat':
            stats.update(hit=None, height=0., median=0., spread98=0.)
        return stats

    monkeypatch.setattr(stream, 'evaluate', evaluate)
    checker = stream.SampleStream(SampleSettings())
    checker.feed(pipe, dict(start_index=0, samples=len(x), triggers=triggers))
    return checker.finished


DENSE = range(0, 1000, 100)
SPARSE = range(0, 1000, 200)


def test_only_pool_clipped_with_clipped(monkeypatch):
    rows = indexed(monkeypatch, [DENSE] * 4, ['top_clipped', 'ok', 'top_clipped', 'top_clipped'])
    assert [(r['start'], r['stop']) for r in rows] == [(0, 1), (1, 2), (2, 4)]
    assert [r['quality'] for r in rows] == ['top_clipped', 'ok', 'top_clipped']
    assert rows[0]['sparse'] and not rows[-1]['sparse']
    assert rows[-1]['first_sample'] == 2000 and rows[-1]['end_sample'] == 4000


@pytest.mark.parametrize(('interval_ms', 'shift', 'expected'), [
    (125, .09, ['WARMUP', 'NG']),
    (250, .20, ['WARMUP', 'NG']),
    (250, .09, ['UNKNOWN', 'UNKNOWN']),
    (125, 0., ['WARMUP', 'OK']),
    (250, 0., ['UNKNOWN', 'UNKNOWN']),
])
def test_clipped_sparse_crossings(interval_ms, shift, expected):
    # 单块只含一条完整振幅削顶的轨迹。相邻块的中心交替漂移。
    checker = stream.SampleStream(SampleSettings())
    checker.steps = (.01, .01)
    x = np.linspace(-1., 1., 100)
    beam = np.minimum(1.27, 1.8 * (1 - np.abs(x)))
    for i, t in enumerate(range(0, 4001, interval_ms)):
        scan = x + shift * (-1)**i
        checker._trigger(i * 100, (i+1) * 100, t, [(scan, beam, np.ones_like(x, dtype=bool))])
    assert [r['status'] for r in checker.finished] == expected
    assert all(r['quality'] == 'top_clipped' and r['n50'] == 2000 // interval_ms
               for r in checker.finished)


def test_sparse_changeover_and_short_tail(monkeypatch):
    rows = indexed(monkeypatch, [SPARSE] * 5, ['ok', 'ok', 'flat', 'flat', 'ok'])
    assert rows[1]['phase'] == 'changeover' and rows[1]['baseline_s'] == 2
    assert rows[-1]['quality'] == 'trigger_gap' and rows[-1]['status'] == 'UNKNOWN'


@pytest.mark.parametrize('gap', [range(200, 1000, 100), [0, 100, 500, 600, 700, 800, 900]])
def test_actual_gap_breaks_confirmation(monkeypatch, gap):
    rows = indexed(monkeypatch, [DENSE, range(0, 900, 100), gap, DENSE], ['ok'] * 4, hit=True)
    invalid, = [i for i, row in enumerate(rows) if row['quality'] == 'trigger_gap']
    assert rows[invalid]['status'] == 'UNKNOWN'
    assert rows[invalid + 1]['status'] == 'WARMUP'


def test_seven_triggers_cannot_vote_even_over_two_seconds(monkeypatch):
    rows = indexed(monkeypatch, [DENSE, [250, 500, 750], range(0, 1000, 250)], ['ok'] * 3, hit=True)
    assert rows[-1]['stop'] - rows[-1]['start'] == 2
    assert rows[-1]['status'] == 'UNKNOWN' and rows[-1]['hit'] is None


@pytest.mark.parametrize(('key', 'limit'), [('MAX_TRIGGERS', 15), ('MAX_POINTS', 1500)])
def test_merge_respects_capacity(monkeypatch, key, limit):
    monkeypatch.setattr(stream, key, limit)
    rows = indexed(monkeypatch, [DENSE, DENSE], ['top_clipped'] * 2)
    assert [r['stop'] for r in rows] == [1, 2]
    assert all(r['sparse'] and r['hit'] is None for r in rows)
