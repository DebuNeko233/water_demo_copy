"""原始电压定位独立于渲染、像素掩码和主判定。"""
from dataclasses import asdict, replace
from time import monotonic

import numpy as np

from zhuru_wave_backend.services.acquisition import Chunk
from zhuru_wave_backend.services.live_wave_capture import LiveWaveCapture
from zhuru_wave_backend.services.scope_data import snapshot_data
from zhuru_wave_backend.services.point_tracking import PointTracker
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.video_stream import PythonVideoStream, WaveVideoOpenInput, VideoSeekInput, VideoNextInput
from zhuru_wave_backend.services.waveform_detection import WaveSettings, render_waveform_frame
from zhuru_wave_backend.services.waveform_pipeline import WaveformPipeline
from zhuru_wave_backend.services.waveform_profile import WaveProfile
from test_monitor_phase_one import LAYOUT


def locate(data):
    source = VideoSourceSettings(kind='demo')
    p = WaveformPipeline(source, .5, data=data)
    p.project(p.window(0))
    p.trace.fill(False)
    p.density.fill(0)
    return p.points.fit(source)


def test_linked_height_keeps_horizontal_bounds_and_baseline_guard():
    data = generate('normal', 42, 1, 10000)[:5000]
    before = locate(data)
    changed = data.copy()
    changed[:, 1] = .8 * changed[:, 1] + .35
    changed[:, 2] = .08 + .75 * (changed[:, 2] - .2)
    after = locate(changed)
    tracker = PointTracker()
    initial = before.layout
    adjusted = replace(initial, center_x=initial.center_x+5, inner_half_width=initial.inner_half_width-4,
                       baseline=replace(initial.baseline, y=initial.baseline.y+3))
    cfg = WaveSettings(height_anchor=(before.top, before.base), center_anchor=initial.center_x,
                       width_anchor=(initial.outer_half_width, initial.inner_half_width, initial.top_half_width))
    assert tracker.follow(before, adjusted, cfg)[1].rectangles() == adjusted.rectangles()
    bounds, layout = tracker.follow(after, adjusted, cfg)
    assert bounds == (after.top, after.base)
    profile = WaveProfile(layout=adjusted, settings=cfg)
    proposal = after.suggestion(profile)
    assert proposal['tracked_layout'] == asdict(layout)
    assert proposal['layout'] == asdict(after.layout)
    delta = after.top - before.top
    assert delta > 75
    assert layout.baseline == adjusted.baseline
    for n, (x, y, right, bottom) in adjusted.rectangles().items():
        assert layout.rectangles()[n] == (x, y + delta, right, bottom + delta if n in (5, 6) else bottom)
    assert tracker.follow(replace(after, top=after.top+2), adjusted, cfg)[1] == layout
    assert tracker.follow(None, adjusted, cfg) == (None, layout)
    assert tracker.follow(before, adjusted, cfg)[1].rectangles() == adjusted.rectangles()
    assert PointTracker().follow(None, adjusted, cfg) == (None, None)
    flat = data.copy()
    flat[:, 2] = .2
    flat[100, 2] = 2
    assert locate(flat) is None


def test_preview_seek_detect_and_archive_reuse_raw_layout_without_trace(monkeypatch):
    orig = RawWaveCapture.advance
    def erase_image(cap):
        ok = orig(cap)
        if ok:
            cap.pipeline.trace.fill(False)
        return ok
    monkeypatch.setattr(RawWaveCapture, 'advance', erase_image)
    stream = PythonVideoStream()
    src = VideoSourceSettings(kind='demo', demo_case='intermittent')
    saved = asdict(LAYOUT)
    try:
        def view(t):
            return stream.seek(VideoSeekInput(session_id=sid, time_s=t))['result']
        opened = stream.open(WaveVideoOpenInput(), src, LAYOUT, WaveSettings())
        sid = opened['session_id']
        initial = opened['frame']['result']['active_layout']
        moved = view(2.5)['active_layout']
        assert moved['baseline'] == initial['baseline'] == saved['baseline']
        assert moved['split_y'] - initial['split_y'] == moved['top_y'] - initial['top_y']
        assert moved['bottom_y'] == initial['bottom_y'] == LAYOUT.bottom_y
        assert moved['top_y'] - initial['top_y'] > 30
        stream.set_detection(sid, True)
        result = view(2.5)
        # 开始时重定七区一次，后续跳转只能改变高度，不能重新对齐下移的基线。
        samples = generate('intermittent', src.demo_seed, src.demo_duration, src.demo_sample_rate)
        start = round(2.5 * src.demo_sample_rate)
        expected = locate(samples[start:start+round(src.raw_window_s*src.demo_sample_rate)])
        active = result['active_layout']
        assert active == asdict(expected.layout) and active != moved
        assert result['pixel_counts'] == [0]*6
        assert result['raw_check']['mode'] == 'decide'
        assert asdict(LAYOUT) == saved
        image = render_waveform_frame(np.zeros((480,640,3),np.uint8), LAYOUT, result)
        assert image[active['baseline']['y'], 320].any()
        side_x = active['center_x'] - active['outer_half_width'] + 4
        assert image[active['split_y'], side_x].any()
        assert not image[active['split_y'] - 1, side_x].any()
        assert image[active['top_y'], 320].any()
        assert not image[initial['top_y'], 320].any()
        stream.set_detection(sid, True)  # 重复的开始请求不能重置本轮标定。
        normal = view(0)
        shift = normal['tracked_bounds'][0] - expected.top
        assert shift < -30
        assert normal['active_layout'] == asdict(expected.layout.follow_top(shift))
        stream.set_detection(sid, False)
        stream.set_detection(sid, True)
        assert view(0)['active_layout'] == asdict(locate(samples[:round(src.raw_window_s*src.demo_sample_rate)]).layout)
        fixed = stream.open(WaveVideoOpenInput(detecting=True), src, LAYOUT, WaveSettings(track_points=False))
        assert not fixed['frame']['result'].get('active_layout')
    finally:
        stream.close()


def test_rolling_sample_budget_and_seek_match_full_projection():
    data = generate('normal', 42, 2, 40000)
    src = VideoSourceSettings(kind='demo', raw_window_s=1.)
    a = WaveformPipeline(src, 2, data=data)
    b = WaveformPipeline(src, 2, data=data)
    for i in range(7):
        a.project(a.window(i))
    b.project(b.window(6))
    assert a.points.fit(src) == b.points.fit(src)
    assert a.points.fit(src) is not None
    assert sum(len(indices) for indices, _, _ in a.points.blocks) <= a.points.budget+2


def test_hardware_accumulates_partial_trigger_points_without_crossing_gaps():
    src = VideoSourceSettings(kind='hantek', scan_channel='Y1', beam_channel='X1', ttlb_channel='X2')
    cap = LiveWaveCapture(src, start=False)
    cap.trace_enabled = False
    data = generate('normal', 42, 1, 10000)[:4000]
    samples = np.column_stack((data[:, 2], data[:, 1], np.zeros(len(data)))).astype('<f4')
    samples[::50, 2] = .2
    samples[::50, 0] = 2.15
    clock = monotonic()
    def push(i):
        block = samples[100*i:100*i+100]
        cap.accept(Chunk(i, i*100, 10000, block, i*10, clock+i*.01), cap.reader.stats())
    try:
        push(0)
        assert cap.pipeline.points.fit(src) is None
        for i in range(1, 36):
            push(i)
        fit = cap.pipeline.points.fit(src)
        assert fit and 85 <= fit.peak_y <= 95 and 380 <= fit.base <= 393
        assert abs(fit.top - 96) <= 1
        assert len(snapshot_data(cap)['batches']) == 36
        push(37)
        assert cap.pipeline.points.fit(src) is None
    finally:
        cap.release()


def test_unanchored_vertical_tracking_clamps_and_keeps_shared_boundary():
    fit = locate(generate('normal', 42, 1, 10000)[:5000])
    tracker = PointTracker()
    for peak in (0, 91, 360):
        _, active = tracker.follow(replace(fit, top=peak), LAYOUT, WaveSettings())
        assert active.baseline == LAYOUT.baseline
        assert active.split_y - active.top_y == LAYOUT.split_y - LAYOUT.top_y
        assert 0 <= active.top_y < active.split_y <= LAYOUT.bottom_y - 8
        if peak == 91:
            assert (active.split_y + active.top_y) // 2 == 91
        for n in (1, 2, 3, 4):
            x, _, right, bottom = LAYOUT.rectangles()[n]
            assert active.rectangles()[n] == (x, active.split_y, right, bottom)
            assert active.rectangles()[5][3] == active.rectangles()[6][3] == active.split_y


def test_shared_row_is_counted_once_when_top_moves():
    from zhuru_wave_backend.services.waveform_detection import WaveformDetector

    detector = WaveformDetector(LAYOUT, WaveSettings())
    for i, shift in enumerate((-50, 0, 60)):
        active = LAYOUT.follow_top(shift)
        mask = np.zeros((active.height, active.width), bool)
        # 分界线上方两点属于顶框，分界行四点各属于一个侧框。
        s, c = active.split_y, active.center_x
        mask[s - 1, [c - 1, c]] = True
        mask[s, [c - active.outer_half_width, c - 1, c, c + active.outer_half_width - 1]] = True
        result = detector.process(None, i * .04, trace_mask=mask, point_geometry=(None, active))
        assert result['pixel_counts'] == [1] * 6
        assert result['active_rows'] == [active.top_y, s, LAYOUT.bottom_y]

def test_start_on_baseline_waits_for_points_without_restarting_raw_stream(monkeypatch):
    src = VideoSourceSettings(kind='demo', demo_duration=4., demo_sample_rate=10000)
    samples = generate('normal', 42, 4, 10000)
    samples[:15000, 2] = .2
    cap = RawWaveCapture(src, calibration_data=samples)
    monkeypatch.setattr('zhuru_wave_backend.services.video_stream.open_capture', lambda _: cap)
    stream = PythonVideoStream()
    try:
        opened = stream.open(WaveVideoOpenInput(detecting=True), src, None, WaveSettings())
        req = VideoNextInput(session_id=opened['session_id'])
        results = [opened['frame']['result']] + [stream.next(req)['result'] for _ in range(90)]
        assert all(not r.get('active_layout') and r['baseline_pixels'] is None for r in results[:30])
        assert results[29]['raw_check']['phase'] == 'standby'
        fitted = [r for r in results if r.get('active_layout')]
        assert fitted and all(r['active_layout']['baseline'] == fitted[0]['active_layout']['baseline']
                              for r in fitted)
        assert len([w for r in results for w in r['raw_check']['windows']]) == 3
    finally:
        stream.close()
