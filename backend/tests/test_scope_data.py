"""传输的是显示采样和断笔标记。分窗、降采样和切换来源不能改变原始信号。"""
from base64 import b64decode
import json
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from sample_backend.main import create_app
from sample_backend.services.scope_data import DisplayWindow, encode, snapshot_data, timed_path
from sample_backend.services.raw_wave_capture import RawWaveCapture
from sample_backend.services.video_source import VideoSourceSettings, VideoSourceStore


def unpack(path):
    data = b64decode(path, validate=True)
    n, extra = divmod(len(data), 9)
    assert not extra
    return np.frombuffer(data, '<f4', count=2*n).reshape(n, 2), list(data[n*8:])


def test_visible_samples_connect_in_time_order_except_recorded_gaps():
    x = np.arange(12, dtype=float)
    visible = x != 4
    xy, links = unpack(encode(x, -x, visible, [0, 8], budget=6))
    assert xy[:, 0].tolist() == [0, 2, 5, 7, 9, 11]
    np.testing.assert_array_equal(xy[:, 1], -xy[:, 0])
    assert links == [0, 1, 1, 1, 0, 1]
    assert unpack(encode(x, x, visible, join=True))[1] == [1]*11
    assert encode(x, x, ~np.ones(12, bool), []) == ''


def test_preview_incremental_and_seek():
    cap = RawWaveCapture(VideoSourceSettings(kind='demo', demo_duration=2, demo_sample_rate=10000))
    cap.trace_enabled = False
    view = DisplayWindow()
    try:
        assert cap.advance()
        first = view.offline(cap)
        assert first['reset'] and cap.fps == 30
        assert cap.advance()
        before = cap.pipeline.density.copy()
        second = view.offline(cap)
        assert not second['reset'] and second['batches'][0]['start'] == first['end']
        assert len(json.dumps(second)) < len(json.dumps(first)) / 4
        assert unpack(second['batches'][0]['paths'][0])[1][0] == 1
        assert snapshot_data(cap)['reset']
        np.testing.assert_array_equal(before, cap.pipeline.density)
        assert cap.seek(0) and cap.advance()
        assert view.offline(cap) == first
    finally:
        cap.release()


def test_live_delivery_gap_and_gate():
    source = VideoSourceSettings(kind='hantek', ttlb_channel='X2')
    pipe = SimpleNamespace(rate=1250000, columns=(0, 1), ttl=2, _visible=lambda x, y, valid: valid)
    chunk = SimpleNamespace(received=1., start=0, samples=np.array([[0, 0, 0], [1, 1, .2], [2, 1, .1]]))
    cap = SimpleNamespace(previous=chunk, quality='', pipeline=pipe, source=source)
    view = DisplayWindow()
    view.ingest(cap)
    packet = view.live(cap, 1.1)
    xy, links = unpack(packet['batches'][0]['paths'][0])
    assert packet['sample_rate'] == 1250000
    assert np.frombuffer(b64decode(packet['batches'][0]['steps'][0]), '<u2').tolist() == [0, 2]
    assert xy.tolist() == [[0, 0], [2, 1]] and links == [0, 1]
    assert packet['reset'] and not view.live(cap, 1.2)['batches']
    chunk.received = 1.25
    view.ingest(cap)
    assert unpack(view.live(cap, 1.26)['batches'][0]['paths'][0])[1] == [1, 1]
    cap.quality = 'ACQUISITION_GAP'
    view.ingest(cap)
    after_gap = view.live(cap, 1.3)
    assert after_gap['reset'] and unpack(after_gap['batches'][0]['paths'][0])[1] == [0, 1]
    cap.previous = None
    view.ingest(cap)
    cleared = view.live(cap, 1.3)
    assert cleared['reset'] and not cleared['batches']


def test_retired_routes_and_old_source_settings(tmp_path):
    routes = set(create_app().openapi()['paths'])
    assert '/api/waveform/open' in routes
    assert not any(p.startswith(('/api/detection/', '/api/stations/')) for p in routes)
    assert '/api/video/open' not in routes and '/api/users/settings' not in routes
    path = tmp_path/'source.json'
    for kind in ('file', 'usb', 'rtsp'):
        with pytest.raises(ValidationError):
            VideoSourceSettings(kind=kind)
        path.write_text(json.dumps({'kind':kind, 'file_path':'old'}))
        migrated = VideoSourceStore(path).current()
        assert migrated.kind == 'csv' and not migrated.raw_id


@pytest.mark.parametrize('mode', ['xy', 'crt'])
@pytest.mark.parametrize('indexed', [False, True])
def test_playback_joins_visible_points_across_turnaround_and_trigger(mode, indexed):
    from sample_backend.services.scope_render import render

    samples = np.array([[2, 1, 0], [-1, 2, 0], [5, 5, .2], [1, 4, 0], [0, 2, 0]], '<f4')
    triggers = np.array([[0, 3, 50], [3, 2, 100]]) if indexed else None
    window = samples, ['X1', 'Y1', 'X2'], 1000, triggers, 0, [], False
    req = SimpleNamespace(mode=mode, x='X1', y='Y1', ttl='X2', start=0)
    view = render(window, req)['display']
    xy, links = unpack(view['batches'][0]['paths'][0])
    assert xy.tolist() == [[2, 1], [-1, 2], [1, 4], [0, 2]]
    assert links == [0, 1, 1, 1]


def test_fit_timing_retains_original_link_flags_and_marks_only_real_gaps():
    x = np.arange(100)
    visible = (x < 15) | (x >= 39)
    triggers = np.array([[500, 63, 0], [563, 37, 1]])
    path, timing, last = timed_path(x, -x, visible, 1_000_000, start=500,
                                   triggers=triggers, join=True, previous=499)
    assert path == encode(x, -x, visible, join=True)
    assert last == 599
    steps = np.frombuffer(b64decode(timing), '<u2')
    assert x[visible][steps == 0].tolist() == [0, 39, 63]
    assert np.all(steps[steps > 0] == 1)
    _, timing, _ = timed_path(x, x, visible, 1_000_000, budget=4)
    assert np.frombuffer(b64decode(timing), '<u2').tolist() == [0, 0, 25, 25]
    _, timing, _ = timed_path(x, x, visible, 1_000_000, budget=1)
    assert b64decode(timing) == bytes(2)


def test_fit_timing_across_slow_contiguous_batches_and_gated_points():
    x = np.arange(5)
    _, timing, _ = timed_path(x, x, x != 2, 10000, start=5, previous=4, join=True)
    assert np.frombuffer(b64decode(timing), '<u2').tolist() == [1, 1, 0, 1]
    _, timing, _ = timed_path(x, x, x >= 0, 1250000, positions=np.array([10, 11, 14, 30, 31]))
    assert np.frombuffer(b64decode(timing), '<u2').tolist() == [0, 1, 3, 0, 1]


def test_only_xy_playback_supplies_fit_timing_for_independent_triggers():
    from sample_backend.services.scope_render import render
    samples = np.arange(20).reshape(10, 2)
    req = SimpleNamespace(mode='xy', x='X1', y='Y1', ttl=None, start=0)
    window = (samples, ['X1', 'Y1'], 1250000, np.array([[10, 5, 0], [15, 5, 2]]), 10, [], False)
    display = render(window, req)['display']
    assert display['sample_rate'] == 1250000
    batch = display['batches'][0]
    assert np.frombuffer(b64decode(batch['steps'][0]), '<u2').tolist() == [0, 1, 1, 1, 1] * 2
    archived = render(window, req, evidence={'unit': 'V'})['display']['batches'][0]
    assert archived['paths'] == batch['paths']
    assert 'steps' not in archived
