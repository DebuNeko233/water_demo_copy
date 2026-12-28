"""传输的是显示采样和断笔标记。分窗、降采样和切换来源不能改变原始信号。"""
from base64 import b64decode
import json
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.scope_data import DisplayWindow, encode, snapshot_data, timed_path
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.video_source import VideoSourceSettings, VideoSourceStore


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
    assert unpack(view.live(cap, 1.26)['batches'][0]['paths'][0])[1] == [0, 1]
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
def test_playback_preserves_turnaround_and_uses_timing_for_triggers(mode, indexed):
    from zhuru_wave_backend.services.scope_render import render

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
    assert np.frombuffer(b64decode(timing), '<u2').tolist() == [1, 1, 2, 1]
    _, timing, _ = timed_path(x, x, x >= 0, 1250000, positions=np.array([10, 11, 14, 30, 31]))
    assert np.frombuffer(b64decode(timing), '<u2').tolist() == [0, 1, 3, 0, 1]


def test_evidence_has_xy_fit_timing_and_crossing_protection_without_estimated_arcs():
    from zhuru_wave_backend.services.scope_render import render
    samples = np.arange(20).reshape(10, 2)
    req = SimpleNamespace(mode='xy', x='X1', y='Y1', ttl=None, start=0)
    window = (samples, ['X1', 'Y1'], 1250000, np.array([[10, 5, 0], [15, 5, 2]]), 10, [], False)
    display = render(window, req)['display']
    assert display['sample_rate'] == 1250000
    batch = display['batches'][0]
    assert np.frombuffer(b64decode(batch['steps'][0]), '<u2').tolist() == [0, 1, 1, 1, 1] * 2
    shot = render(window, req, evidence={'unit': 'V'})['display']
    assert shot['protect_crossings'] and shot['sample_rate'] == display['sample_rate']
    archived = shot['batches'][0]
    assert archived['paths'] == batch['paths']
    assert archived['steps'] == batch['steps']
    assert 'seams' not in archived


def test_steep_edges_get_measured_samples_within_budget():
    x = np.arange(121) / 1000
    y = np.clip((np.arange(121) - 50) / 10, 0, 1)
    valid = np.arange(121) != 55
    path, timing, _ = timed_path(x, y, valid, 1250000, budget=13, bounds=(0, 1, 0, 1))
    xy, _ = unpack(path)
    indices = np.rint(xy[:, 0]*1000).astype(int)
    assert len(indices) == 13 and indices[0] == 0 and indices[-1] == 120
    assert np.all(np.diff(indices) > 0) and 55 not in indices
    assert np.any((indices > 50) & (indices < 60))
    np.testing.assert_allclose(xy[:, 1], y[indices])
    np.testing.assert_array_equal(np.frombuffer(b64decode(timing), '<u2')[1:], np.diff(indices))


def test_legacy_boundaries_cut_at_absolute_indices_even_with_gating_and_thinning():
    x = np.arange(30)
    _, timing, _ = timed_path(x, x, x != 6, 1_250_000, start=4090,
                              stride=4096, budget=5, join=True, previous=4089)
    assert np.frombuffer(b64decode(timing), '<u2').tolist() == [1, 0, 7, 7, 7]
    _, timing, _ = timed_path(x, x, x >= 0, 1_250_000, start=4096,
                              stride=4096, join=True, previous=4095)
    assert np.frombuffer(b64decode(timing), '<u2')[0] == 0


def test_legacy_stride_requires_manifest_and_adc_evidence():
    from zhuru_wave_backend.services.display_sampling import legacy_stride
    from zhuru_wave_backend.services.sample_check import legacy
    values = np.zeros((32, legacy.BLOCK, 2), dtype=float)
    values[1::2, :, :] = 31*legacy.STEP
    rec = SimpleNamespace(metadata={}, frames=32*legacy.BLOCK, start_index=0, channels=['X1','Y1'],
                          blocks=lambda a,b: [SimpleNamespace(samples=values.reshape(-1,2)[a:b])])
    assert legacy_stride(rec) == 0
    rec.metadata.update(format='zwraw-v1', source='hantek_sdk_direct_normal', total_frames=legacy.GROUP,
                        continuity='UNVERIFIED_vendor_normal_trigger_windows_may_have_gaps')
    assert legacy_stride(rec) == 4096
    values[:, legacy.BLOCK//2, 0] += 29*legacy.STEP
    assert legacy_stride(rec) == 0


def test_arc_seams_keep_zero_steps_and_exclude_gaps_and_long_blanking():
    x = np.arange(64)
    triggers = np.array([[0, 16, 0], [16, 16, 1], [32, 16, 2], [48, 16, 3]])
    for meta in (dict(stride=16), dict(triggers=triggers)):
        seams = []
        path, timing, _ = timed_path(x, x, (x < 33) | (x >= 51), 1e6,
                                     cuts=[32], seams=seams, **meta)
        assert seams == [[16]]
        assert unpack(path)[1][32] == 0
        steps = np.frombuffer(b64decode(timing), '<u2')
        assert np.flatnonzero(steps == 0).tolist() == [0, 16, 32, 33]
    seams = []
    _, timing, _ = timed_path(x, x, x >= 0, 1e6, start=64, previous=63, hardware=True, seams=seams)
    assert seams == [[0]] and b64decode(timing)[:2] == bytes(2)


def test_legacy_xy_playback_passes_candidates_but_evidence_and_time_views_do_not():
    from zhuru_wave_backend.services.scope_render import render
    samples = np.arange(64).reshape(32, 2)
    req = SimpleNamespace(mode='xy', x='X1', y='Y1', ttl=None, start=0, channels=['X1'])
    window = (samples, ['X1', 'Y1'], 1250000, None, 12, [20], False)
    batch = render((*window, 16), req)['display']['batches'][0]
    assert batch['seams'] == [[4]]
    assert np.frombuffer(b64decode(batch['steps'][0]), '<u2')[4] == 0
    assert 'seams' not in render(window, req, evidence={'unit':'V'})['display']['batches'][0]
    req.mode = 'split'
    assert render(window, req)['display']['cuts'] == [20]


@pytest.mark.parametrize('result', [
    {'status': 'NG'},
    {'status': 'OK', 'raw_check': {'checks': {'inner_cross': {'mode': 'observe', 'hit': True}}}},
    {'status': 'OK', 'raw_check': {'windows': [{'status': 'NG'}, {'status': 'OK'}]}},
    {'status': 'UNKNOWN', 'raw_check': {'windows': [{'checks': {'inner_cross': {'hit': True}}}]}},
    {'status': 'WARMUP', 'raw_check': {'windows': [{'checks': {'central_cross': {'hit': True}}}]}},
    {'status': 'OK', 'raw_check': {'checks': {'central_cross': {'mode': 'observe', 'hit': True}}}},
])
def test_display_protects_any_crossing_or_ng_until_delivery(result):
    view = DisplayWindow()
    cap = SimpleNamespace(source=VideoSourceSettings(kind='hantek'), pipeline=SimpleNamespace(rate=1e6))
    view.observe_result(result)
    view.observe_result({'status': 'OK'})
    assert view.live(cap, 2)['protect_crossings'] is True
    view.observe_result({'status': 'OK', 'raw_check': {'checks': {'inner_cross': {'hit': False}}}})
    assert 'protect_crossings' not in view.live(cap, 3)
    view.observe_result(result)
    cap.previous = None
    view.ingest(cap)
    assert 'protect_crossings' not in view.live(cap, 4)


def test_capture_window_is_independent_of_saved_file_window(tmp_path):
    path = tmp_path / 'source.json'
    path.write_text(json.dumps({'kind': 'hantek', 'raw_window_s': .04}))
    store = VideoSourceStore(path)
    assert store.current().capture_window_ms == 250
    store.save(store.current().model_copy(update={'capture_window_ms': 375}))
    restored = VideoSourceStore(path).current()
    assert restored.capture_window_ms == 375
    assert restored.raw_window_s == .04


@pytest.mark.parametrize('kind,window_ms,span,count', [
    ('hantek', 20, .02, 1), ('hantek', 250, .25, 3), ('hantek', 500, .5, 4),
    ('hantek', 2000, 2., 5), ('live_demo', 250, .04, 1),
])
def test_capture_window_only_crops_live_hardware_display(kind, window_ms, span, count):
    source = VideoSourceSettings(kind=kind, raw_window_s=.04, capture_window_ms=window_ms)
    pipe = SimpleNamespace(rate=1250000, columns=(0, 1), ttl=None, _visible=lambda x, y, valid: valid)
    cap = SimpleNamespace(quality='', pipeline=pipe, source=source)
    view = DisplayWindow()
    times = [1.1, 1.6, 1.8, 1.9, 1.99]
    for i, received in enumerate(times):
        cap.previous = SimpleNamespace(received=received, start=i*2, samples=np.array([[0., 1.], [1., 2.]]))
        view.ingest(cap)
    packet = view.live(cap, 2.)
    assert packet['end'] - packet['begin'] == pytest.approx(span)
    assert [b['stop'] for b in packet['batches']] == times[-count:]
    assert packet['trail_span'] == .15
    assert packet['sample_rate'] == 1250000
    assert source.raw_window_s == .04


def test_csv_display_uses_playhead_when_analysis_freezes(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    path = tmp_path / 'wave.csv'
    t = np.arange(10000) / 10000
    np.savetxt(path, np.column_stack((t, t, t)), delimiter=',', header='time_s,scan,beam', comments='')
    store = VideoSourceStore()
    source = store.save(VideoSourceSettings(kind='csv', raw_window_s=.5, capture_window_ms=375),
                        csv_path=str(path))
    assert source.import_window_ms == 250
    summaries = []
    for ms in (20, 250, 2000):
        store.save(source.model_copy(update={'import_window_ms': ms}))
        restored = VideoSourceStore().current()
        assert restored.import_window_ms == ms and restored.capture_window_ms == 375
        cap = RawWaveCapture(restored)
        cap.trace_enabled = False
        view = DisplayWindow()
        try:
            assert cap.advance()
            first = view.offline(cap)
            assert (first['begin'], first['end']) == (0, min(ms*10, 10000))
            assert cap.advance()
            second = view.offline(cap)
            if ms == 250:
                assert not second['reset'] and second['batches'][0]['start'] == first['end']
            assert cap.seek(18) and cap.advance()
            assert cap.advance() and not cap.summary['geometry_updated']
            current = view.offline(cap)
            assert current['begin'] == min(6334, max(0, 10000-ms*10))
            assert current['end'] == min(10000, 6334+ms*10)
            evidence = snapshot_data(cap)
            assert (evidence['begin'], evidence['end']) == (5000, 10000)
            summaries.append(cap.summary)
            assert cap.seek(29) and cap.advance()
            tail = view.offline(cap)
            assert (tail['begin'], tail['end']) == (max(0, 10000-ms*10), 10000)
        finally:
            cap.release()
    assert summaries[0] == summaries[1] == summaries[2]


@pytest.mark.parametrize('value', [19, 2001, 250.5, True, '250', None])
def test_import_window_rejects_invalid_values(value):
    with pytest.raises(ValidationError):
        VideoSourceSettings(kind='csv', import_window_ms=value)


@pytest.mark.parametrize('size', [4096, 8192])
def test_gated_display_extent_before_thinning_does_not_recalibrate_detector(size):
    source = VideoSourceSettings(kind='hantek', auto_expand=False, ttlb_channel='X2', device_block_size=size)
    pipe = SimpleNamespace(rate=1250000, columns=(0, 1), ttl=2)
    values = np.zeros((10000, 3))
    values[1:5000, :2] = (4, 3)
    values[0, :2] = (10, 12)
    values[-1] = (99, 99, .2)
    chunk = SimpleNamespace(received=1., start=0, samples=values)
    cap = SimpleNamespace(previous=chunk, quality='', pipeline=pipe, source=source)
    view = DisplayWindow()
    view.ingest(cap)
    packet = view.live(cap, 1.01)
    assert packet['viewport'] == {'auto': False, 'span': .25}
    assert packet['bounds'] == [-3, 3, -.2, 2.2]
    assert packet['batches'][0]['ranges'] == [[0, 10, 0, 12, 0, 4, 0, 3, 9999]]
    assert len(unpack(packet['batches'][0]['paths'][0])[0]) == size
    assert source.beam_max == 2.2 and values[-1, 0] == 99


@pytest.mark.parametrize('count', [1, 2, 7])
def test_sparse_live_batch_preserves_all_gated_extremes(count):
    source = VideoSourceSettings(kind='hantek', ttlb_channel='X2')
    pipe = SimpleNamespace(rate=1250000, columns=(0, 1), ttl=2)
    values = np.array([[5, -2, 0]] * count + [[99, 99, .2]], dtype=float)
    chunk = SimpleNamespace(received=1., start=0, samples=values)
    cap = SimpleNamespace(previous=chunk, quality='', pipeline=pipe, source=source)
    view = DisplayWindow()
    view.ingest(cap)
    packet = view.live(cap, 1.01)
    assert packet['batches'][0]['ranges'] == [[5, 5, -2, -2, 5, 5, -2, -2, count]]
