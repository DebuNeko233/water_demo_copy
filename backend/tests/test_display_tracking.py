"""同窗显示、独立参考、断流和回放。"""
from types import SimpleNamespace

import numpy as np

from zhuru_wave_backend.services.scope_data import DisplayWindow, snapshot_data
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.video_stream import PythonVideoStream, VideoSeekInput, WaveVideoOpenInput
from zhuru_wave_backend.services.waveform_detection import WaveSettings
from test_monitor_phase_one import LAYOUT


def hardware():
    source = VideoSourceSettings(kind='hantek', ttlb_channel='X2', capture_window_ms=250)
    pipe = SimpleNamespace(rate=1250000, columns=(0, 1), ttl=2)
    return SimpleNamespace(pipeline=pipe, source=source, quality='')


def emit(window, cap, t, base, height, *, peak=None, preview_only=False):
    x = np.linspace(-2., 2., 8192)
    y = base + height * np.clip(3 - 2 * abs(x), 0, 1)
    ttl = np.zeros(len(x))
    ttl[0], y[0] = .2, 100
    if peak is not None:
        y[4096] = peak
    cap.previous = SimpleNamespace(received=t, start=round(t*cap.pipeline.rate),
                                   samples=np.column_stack((x, y, ttl)))
    window.ingest(cap)
    return window.live(cap, t, preview_only=preview_only)


def test_visible_peak_before_sampling_and_baseline_after_block_expiry():
    cap = hardware()
    window = DisplayWindow(track=True)
    first = emit(window, cap, 1., .5, 4, peak=7.)['tracking']
    assert 7 < first['top'] < 7.5
    assert first['baseline_bottom'] < first['baseline'] < .5 < first['bottom']
    assert emit(window, cap, 1.2, .5, 4)['tracking']['top'] == first['top']
    # 两个旧块都离开 250 ms 显示窗，但仍然在 500 ms 检测窗内。
    current = emit(window, cap, 1.46, -.4, 2)
    edges = current['tracking']
    assert 1.6 < edges['top'] < 1.8
    assert edges['baseline'] < -.4 < edges['bottom']
    assert window.keyframe(current, None)['tracking'] == edges
    assert emit(window, cap, 1.75, .7, 6)['tracking']['top'] > 6.7


def test_idle_holds_geometry_and_gap_forgets_it():
    window = DisplayWindow(track=True)
    cap = hardware()
    assert 'tracking' not in emit(window, cap, 1., .5, 0)
    edges = emit(window, cap, 1.3, .5, 4)['tracking']
    assert emit(window, cap, 1.6, .5, 0)['tracking'] == edges
    assert 'tracking' not in window.live(cap, 2.)
    cap.quality = 'ACQUISITION_GAP'
    assert 'tracking' not in emit(window, cap, 2.1, .5, 0)


def test_archive_preview_does_not_move_live_boxes_or_consume_batches():
    window = DisplayWindow(track=True)
    cap = hardware()
    original = emit(window, cap, 1., .5, 4)['tracking']
    preview = emit(window, cap, 1.3, .5, 4.15, preview_only=True)
    assert original['top'] < preview['tracking']['top'] < .5 + 4.15 * 1.035
    frame = window.live(cap, 1.3)
    assert frame['tracking'] == preview['tracking'] and len(frame['batches']) == 1


def test_tracking_has_no_feedback_into_detection_or_saved_calibration():
    source = VideoSourceSettings(kind='demo', demo_case='intermittent')
    stream = PythonVideoStream()
    try:
        opened = stream.open(WaveVideoOpenInput(detecting=True), source, LAYOUT, WaveSettings())
        first = opened['frame']
        sid = opened['session_id']
        assert 'tracking' not in snapshot_data(stream._cap)
        guard = first['result']['active_layout']['baseline']
        changed = stream.seek(VideoSeekInput(session_id=sid, time_s=2.5))
        assert changed['display']['tracking']['top'] < first['display']['tracking']['top']
        assert changed['result']['active_layout']['baseline'] == guard
        replay = stream.seek(VideoSeekInput(session_id=sid, time_s=0))
        assert replay['display']['tracking'] == first['display']['tracking']
        fixed = stream.open(WaveVideoOpenInput(detecting=True), source, LAYOUT, WaveSettings(track_points=False))
        assert 'tracking' not in fixed['frame']['display']
        stream.align(fixed['session_id'])
        assert 'tracking' in stream.seek(VideoSeekInput(session_id=fixed['session_id'], time_s=0))['display']
    finally:
        stream.close()


def test_crown_centers_on_plateau_not_isolated_code_or_denser_half():
    from zhuru_wave_backend.services.display_tracking import DisplayTracker

    def measure(x, y):
        tracker = DisplayTracker()
        tracker.add(1, x, y, np.ones(len(x), dtype=bool), [x.min(), x.max(), y.min(), y.max()])
        frame = {'begin': 0}
        tracker.attach(frame)
        return frame['tracking']

    x = np.linspace(-2., 2., 960)
    y = .5 + 4 * np.clip(3 - 2 * abs(x), 0, 1)
    flat = measure(x, y)
    assert flat['crown_center'] == 4.5
    y[500] = 7.
    single = measure(x, y)
    assert single['top'] > 7
    assert single['crown_half'] == flat['crown_half']
    assert single['crown_center'] == flat['crown_center']
    y[500] = 4.5
    y[(x > 0) & (y == 4.5)] = 3.9
    # 多出一段左侧平台，左右仍应等权。稀疏触发一样能在两半取样。
    extra = (x < 0) & (x > -.5)
    for step in (1, 4):
        a = measure(np.r_[x, x[extra]][::step], np.r_[y, y[extra]][::step])
        m, h = a['crown_center'], a['crown_half']
        assert abs(m - 4.2) < .01
        assert a['bottom'] < m - h < 3.9 < 4.5 < m + h


def test_crown_expands_symmetrically_for_supported_shoulder_and_releases():
    cap = hardware()
    window = DisplayWindow(track=True)
    first = emit(window, cap, 1., .5, 4)['tracking']
    block = cap.previous.samples.copy()
    block[2100:2105, 1] = 5.
    cap.previous = SimpleNamespace(received=1.3, start=1625000, samples=block)
    window.ingest(cap)
    second = window.live(cap, 1.3)['tracking']
    assert second['crown_center'] == first['crown_center'] == 4.5
    assert second['crown_center'] + second['crown_half'] > 5.
    third = emit(window, cap, 1.6, .5, 4)['tracking']
    assert first['crown_half'] < third['crown_half'] < second['crown_half']


def test_partial_crown_holds_previous_center_until_both_halves_return():
    from zhuru_wave_backend.services.display_tracking import DisplayTracker

    tracker = DisplayTracker()
    x = np.linspace(-2., 2., 960)
    for i, level in enumerate([4., 6., 5.]):
        y = .5 + level * np.clip(3 - 2 * abs(x), 0, 1)
        valid = np.ones(len(x), dtype=bool)
        if i == 1:
            valid[(x > 0) & (y > 1.)] = False
        tracker.add(i + 1, x, y, valid, [x.min(), x.max(), y.min(), y.max()])
        tracker.expire(i)
        frame = {'begin': i}
        tracker.attach(frame)
        edges = frame['tracking']
        assert edges['crown_center'] == (4.5 if i < 2 else 5.5)
        if i == 1:
            assert edges['top'] > 6.5


def test_both_shoulders_expand_below_lower_turn_without_moving_platform_or_baseline():
    from zhuru_wave_backend.services.display_tracking import DisplayTracker
    from zhuru_wave_backend.services.point_tracking import fit_points

    x = np.linspace(-2.5, 2.5, 8192)
    src = VideoSourceSettings(kind='demo')
    for sign in (-1, 1):
        # 一侧肩部向外伸、向下倾斜，另一侧保持平直。两个方向的低肩都要入框。
        distance = x * sign
        y = np.interp(distance, [-2.5, -1.45, -1., .65, 1.36, 1.82, 2.5],
                      [.2, .2, 1.8, 1.8, 1.52, .2, .2])
        tracker = DisplayTracker()
        tracker.add(1, x, y, np.ones(len(x), dtype=bool), [x.min(), x.max(), y.min(), y.max()])
        display = {'begin': 0}
        tracker.attach(display)
        a = display['tracking']
        assert abs(a['crown_center'] - 1.8) < .01
        assert a['crown_center'] - a['crown_half'] < 1.52
        fit = fit_points(x, y, src)
        layout = fit.layout
        for vx, vy in ((sign * 1.36, 1.52), (-sign, 1.8)):
            assert a['crown_left'] < vx < a['crown_right']
            assert abs(vx * 592 / 6) < layout.top_half_width
            assert layout.top_y < 456 - (vy + .2) * 432 / 2.4 < layout.split_y
        assert layout.center_x == layout.baseline.x + layout.baseline.width / 2 == 320
        assert layout.top_y + layout.split_y == 2 * fit.top
