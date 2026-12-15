"""传输的是显示采样和断笔标记。分窗、降采样和切换来源不能改变原始信号。"""
from base64 import b64decode
import json
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from sample_backend.main import create_app
from sample_backend.services.scope_data import DisplayWindow, encode, snapshot_data
from sample_backend.services.raw_wave_capture import RawWaveCapture
from sample_backend.services.video_source import VideoSourceSettings, VideoSourceStore


def unpack(path):
    data = b64decode(path, validate=True)
    n, extra = divmod(len(data), 9)
    assert not extra
    return np.frombuffer(data, '<f4', count=2*n).reshape(n, 2), list(data[n*8:])


def test_gate_trigger_and_sampling_budget():
    x = np.arange(12, dtype=float)
    visible = x != 4
    xy, links = unpack(encode(x, -x, visible, [0, 8], budget=6))
    assert xy[:, 0].tolist() == [0, 2, 5, 7, 9, 11]
    np.testing.assert_array_equal(xy[:, 1], -xy[:, 0])
    assert links == [0, 1, 0, 1, 0, 1]
    assert not any(unpack(encode(x, x, visible, [], dots=True))[1])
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
        assert snapshot_data(cap)['reset']
        np.testing.assert_array_equal(before, cap.pipeline.density)
        assert cap.seek(0) and cap.advance()
        assert view.offline(cap) == first
    finally:
        cap.release()


def test_live_delivery_gap_and_gate():
    source = VideoSourceSettings(kind='hantek', ttlb_channel='X2')
    pipe = SimpleNamespace(columns=(0, 1), ttl=2, _visible=lambda x, y, valid: valid)
    chunk = SimpleNamespace(received=1., samples=np.array([[0, 0, 0], [1, 1, .2], [2, 1, .1]]))
    cap = SimpleNamespace(previous=chunk, quality='', pipeline=pipe, source=source)
    view = DisplayWindow()
    view.ingest(cap)
    packet = view.live(cap, 1.1)
    xy, links = unpack(packet['batches'][0]['paths'][0])
    assert xy.tolist() == [[0, 0], [2, 1]] and links == [0, 0]
    assert packet['reset'] and not view.live(cap, 1.2)['batches']
    view.ingest(cap)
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
