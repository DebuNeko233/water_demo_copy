"""两框定位和主判定共用基线端点，保持采样流、报警计时与保存配置。"""
from dataclasses import asdict, replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from test_monitor_phase_one import LAYOUT, post, setup
from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.point_tracking import PointTracker, baseline_span, fit_points
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.sample_check.metrics import evaluate
from zhuru_wave_backend.services.sample_check.sections import geometry
from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.video_stream import PythonVideoStream, VideoNextInput, VideoSeekInput, WaveVideoOpenInput
from zhuru_wave_backend.services.wave_errors import InvalidFrame
from zhuru_wave_backend.services.waveform_detection import WaveSettings, render_waveform_frame
from zhuru_wave_backend.services.waveform_pipeline import WaveformPipeline


def test_low_endpoints_define_both_frame_centres_and_scan_offset():
    src = VideoSourceSettings(kind='demo')
    data = generate('normal', 42, 1, 10000)
    _, x, y = data.T
    # 只平移主体，基线两端未动。局部高码向右伸出，不能拖走基线中心。
    x[y > .35] += .36
    x[y > 1.72] += 1.6
    x += .28
    fit = fit_points(x, y, src)
    expected = round(320 + .28 * 592 / 6)
    assert abs(fit.layout.center_x - expected) <= 1
    roi = fit.layout.baseline
    assert roi.x + roi.width / 2 == fit.layout.center_x
    assert fit.layout.bottom_y < fit.base < roi.y
    bounds = baseline_span(x, y, .2, 1.6)
    assert sum(bounds)/2 == pytest.approx(.28, abs=.015)
    row = evaluate([(x, y, np.ones_like(x, dtype=bool))], None, SampleSettings())
    assert row['baseline_bounds'] == pytest.approx(bounds, abs=.02)

    cfg = SampleSettings(center=5)
    # SCAN 全范围受顶部影响，改动它不应改变中心偏移量。
    for midpoint, hit in ((.28, False), (.64, True), (-.08, True)):
        levels = [[(midpoint, width)]*24 for width in (3., 2.8, 2.6)]
        reads = []
        for right in (2.8, 4.5):
            out = dict(baseline_bounds=bounds)
            geometry(levels, cfg, -2.2, right, out)
            assert out['center_offset_pct'] == pytest.approx((midpoint-.28)*20, abs=.1)
            reads.append(out['checks']['center'])
        assert reads[0] == reads[1]
        assert reads[0]['hit'] is hit
    missing = {}
    geometry(levels, cfg, -2.2, 4.5, missing)
    assert 'center' not in missing['checks']


@pytest.mark.parametrize('shift', [-.65, 0., .65])
def test_signed_shift_keeps_the_same_threshold_in_both_directions(shift):
    x = np.tile(np.linspace(-2.5, 2.5, 256), 64)
    y = np.clip((1.65 - abs(x-shift)) / .52, 0, 1) * 1.6 + .2
    for delta in (0, 1.6):
        row = evaluate([(x + delta, y, np.ones_like(x, dtype=bool))], None, SampleSettings(center=8))
        assert row['center_offset_pct'] == pytest.approx(shift * 20)
        assert row['checks']['center']['hit'] is bool(shift)


def test_rare_peak_on_shoulder_survives_decimation_but_one_bad_code_does_not():
    src = VideoSourceSettings(kind='demo', raw_window_s=1.)
    data = generate('normal', 42, 1, 40000)
    _, x, y = data.T
    pos = np.flatnonzero((x < -1.24) & (y > 1.1))[0]
    y[pos:pos+3] = 2.12
    y[pos+120] = 9.
    pipe = WaveformPipeline(src, 1, data=data)
    pipe.project(pipe.window(0))
    assert pipe.points.stride > 1
    fit = pipe.points.fit(src)
    assert fit.projection is None
    assert fit.peak_y == round(456 - 432 * (2.12 + .2) / 2.4) - 1
    assert fit.layout.top_y < fit.peak_y < fit.top
    assert fit.top == pytest.approx(456 - 432 * (1.8 + .2) / 2.4, abs=1)
    assert fit.layout.top_y + fit.layout.split_y == 2 * fit.top
    # 主体低于当前高度时，只剩基线不得生成新的轮廓。
    y[:] = .2
    y[100] = 2.12
    assert fit_points(x, y, src) is None


def test_higher_peak_is_immediate_lower_peak_releases_gradually_and_flat_freezes():
    src = VideoSourceSettings(kind='demo')
    _, x, y = generate('normal', 42, 1, 10000).T
    fit = fit_points(x, y, src)
    tracker = PointTracker()
    cfg = WaveSettings(height_anchor=(fit.top, fit.base))
    def follow(delta, t):
        return tracker.follow(replace(fit, top=fit.top + delta), fit.layout, cfg, at=t)[1]
    start = follow(0, 0.)
    higher = follow(-36, 1/30)
    assert higher.top_y == start.top_y - 36
    falling = follow(0, 2/30)
    assert higher.top_y < falling.top_y < start.top_y
    assert falling.baseline == start.baseline
    assert tracker.follow(None, fit.layout, cfg, at=3/30)[1] == falling
    for i in range(4, 31):
        last = follow(0, i/30)
    assert abs(last.top_y - start.top_y) <= 2


def test_align_while_detecting_with_clipped_view_freezes_on_baseline(monkeypatch):
    src = VideoSourceSettings(kind='demo', scan_min=-1, scan_max=1, beam_min=.3, beam_max=1)
    samples = generate('normal', 2026, 4, 10000)
    samples[10000:20000, 2] += .62
    samples[20000:30000, 2] = .2
    cap = RawWaveCapture(src, calibration_data=samples)
    monkeypatch.setattr('zhuru_wave_backend.services.video_stream.open_capture', lambda _: cap)
    stream = PythonVideoStream()
    try:
        opened = stream.open(WaveVideoOpenInput(detecting=True), src, LAYOUT, WaveSettings())
        sid = opened['session_id']
        result = opened['frame']['result']
        l, r, b, t = result['active_layout']['projection']
        assert l < -2.4 and r > 2.4 and b < .2 and t > 1.8
        assert cap.source == src
        assert render_waveform_frame(np.zeros((480,640,3), np.uint8), LAYOUT, result).any()
        detector, samples_stream = stream._detector, stream._sample_stream
        decision = samples_stream.decision
        before = (detector.last_time, stream._next_index, len(stream._history), samples_stream.expected)
        aligned = stream.align(sid)
        assert aligned['active_layout'] == result['active_layout']
        assert stream._detector is detector and stream._sample_stream is samples_stream
        assert samples_stream.decision is decision and stream._detecting
        assert before == (detector.last_time, stream._next_index, len(stream._history), samples_stream.expected)

        def position(time_s):
            return stream.seek(VideoSeekInput(session_id=sid, time_s=time_s))['result']
        # 峰超出旧坐标，动态扩展。不能把抬升了的基线吸收到下框。
        next_result = position(1)
        newer = next_result['active_layout']
        assert newer['projection'][3] > t
        def guard_voltage(layout):
            _, _, lo, hi = layout['projection']
            return lo + (456 - layout['baseline']['y']) * (hi-lo) / 432
        assert guard_voltage(newer) == pytest.approx(guard_voltage(result['active_layout']), abs=.008)
        assert position(2)['active_layout'] == newer
        with pytest.raises(InvalidFrame, match='保留原框'):
            stream.align(sid)
        assert stream.next(VideoNextInput(session_id=sid))['result']['active_layout'] == newer
        assert stream._detecting
    finally:
        stream.close()


def test_operator_manual_alignment_enables_tracking_for_session_only(monkeypatch, tmp_path):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as client:
        token = setup(client)
        post(client, 'waveform/profile/save', admin_token=token,
             profile=dict(layout=asdict(LAYOUT), settings={'track_points': False}))
        saved = client.get('/api/waveform/profile').json()
        post(client, 'users/login', username='op', password='operator-test')
        opened = post(client, 'waveform/open', detecting=True)
        sid = opened['session_id']
        assert not opened['frame']['result'].get('active_layout')
        aligned = post(client, 'video/align', session_id=sid)
        assert len(aligned['tracked_bounds']) == 2
        assert aligned['active_layout']['baseline'] != asdict(LAYOUT.baseline)
        packet = post(client, 'video/next', session_id=sid)
        assert packet['detecting']
        assert packet['result']['active_layout']['baseline'] == aligned['active_layout']['baseline']
        assert client.get('/api/waveform/profile').json() == saved
        assert client.post('/api/video/align', json={'session_id':'wave-expired'}).status_code == 409
