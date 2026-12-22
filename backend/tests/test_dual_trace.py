"""多轨迹提示的合成对照与录制回放，不把现场未知数据标成真值。"""
from dataclasses import asdict
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.collector_recording import HEADER
from zhuru_wave_backend.services.dual_trace import classify, contours, diagnose
from zhuru_wave_backend.services.raw_signal_simulation import SCENARIOS
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.waveform_detection import WaveLayout


@pytest.mark.parametrize('rate', [10000, 20000, 40000])
@pytest.mark.parametrize('seed', [42, 3407, 2026])
def test_all_scenarios(seed, rate):
    for scenario in SCENARIOS:
        cap = RawWaveCapture(VideoSourceSettings(kind='demo', demo_case=scenario.key,
                                                 demo_sample_rate=rate, demo_seed=seed))
        try:
            for tick in range(12):
                r = diagnose(cap.pipeline, tick)
                groups = {'dual_trace': 2, 'triple_trace': 3, 'quad_trace': 4}.get(scenario.key)
                if groups:
                    assert r['trace_state'] == 'candidate'
                    assert r['trace_groups'] == groups
                    gap = .15 if groups == 2 else .13
                    assert r['trace_gaps'] == pytest.approx([gap]*(groups-1), abs=.015)
                    assert r['trace_gap'] == min(r['trace_gaps'])
                    assert r['trace_fraction'] == min(r['trace_shares'])
                    assert sum(r['trace_shares']) == pytest.approx(1)
                    assert r['trace_confidence'] in ('low', 'medium', 'high')
                elif scenario.key == 'signal_loss':
                    assert r['trace_state'] == 'insufficient'
                else:
                    assert r['trace_state'] == 'no_evidence', (scenario.key, tick, r)
        finally:
            cap.release()


def pulse_train(offsets, height=1., reverse=False):
    # 独立于正式演示生成器的圆角梯形，宽窄交替，单向锯齿扫描。
    index = np.arange(len(offsets))
    x = np.tile(np.linspace(-1.5, 1.5, 120), (len(offsets), 1))
    if reverse:
        x[::2] *= -1
    radius = (.84+.08*np.sin(index*.3))[:, None]
    distance = np.abs(x-np.asarray(offsets)[:, None])
    y = .5*(1-np.tanh((distance-radius)/.05))*np.asarray(height).reshape(-1, 1)
    return x.ravel(), y.ravel()


@pytest.mark.parametrize('offsets', [
    np.linspace(0, .24, 48), np.r_[np.zeros(24), np.full(24,.16)],
    np.r_[.22, np.zeros(47)], np.zeros(48), np.tile([0, .015], 24)])
def test_top_motion_drift_step_and_outlier(offsets):
    x, y = pulse_train(offsets, np.tile([.85, 1.15], 24))
    pairs = contours(x, y, np.ones_like(y, bool), 0, None)
    assert len(pairs) == 48
    assert classify(pairs)['trace_state'] == 'no_evidence'


def test_direction_trigger_and_gate_boundaries():
    x, y = pulse_train(np.tile([.16, 0.], 24), reverse=True)
    gate = np.ones(len(x), bool)
    pairs = contours(x, y, gate, 0, None)
    assert len(pairs) == 24 and classify(pairs)['trace_state'] == 'no_evidence'
    starts = np.arange(0, len(x), 60)
    triggers = np.column_stack([1000+starts, 0*starts+60, starts]).astype('<u8')
    assert not contours(x, y, gate, 1000, triggers)
    gate.reshape(-1, 120)[:, 40:80] = False
    assert not contours(x, y, gate, 0, None)


@pytest.mark.parametrize('scenario', ['dual_trace', 'triple_trace', 'quad_trace'])
def test_frame_seek_and_window_invariance(scenario):
    observed = []
    for width in [.02, .04, .5, 2.]:
        source = VideoSourceSettings(kind='demo', demo_case=scenario, raw_window_s=width)
        cap = RawWaveCapture(source)
        for _ in range(2):
            assert cap.seek(round(.8*cap.fps))
            assert cap.advance()
            assert cap.summary['trace_begin_s'] == .5 and cap.summary['trace_end_s'] == 1.
            observed.append({k:v for k,v in cap.summary.items() if k.startswith('trace_')})
        cap.release()
    assert all(r == observed[0] for r in observed)


@pytest.mark.parametrize('indexed', [True, False])
def test_api_session_split_waits_for_complete_window_or_reports_missing_index(tmp_path, monkeypatch, indexed):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path/'app'))
    x, y = pulse_train(np.tile([0, .12], 24))
    values = np.column_stack([y, np.zeros(len(y)), x]).astype('<f4')
    values[::7, 1] = .2
    # 每第七点为无效高幅干扰，且第一段在完整扫描的中间结束。
    values[::7, 2] = 20
    parts = []
    for j,(a,b) in enumerate([(0, 2340), (2340, len(x))]):
        header = HEADER.pack(b'ZWRAW01\0', 1, 7, 3, 1, 11520., a, b-a, 123, bytes(8))
        name = f'part_{j+1:04}.zwraw'
        (tmp_path/name).write_bytes(header+values[a:b].tobytes())
        parts.append(dict(file=name, start_index=a, frames=b-a))
    path = tmp_path/'metadata.json'
    path.write_text(json.dumps(dict(format='zwraw-v1', channel_names=['Y','TTLB','X'],
                                    total_frames=len(x), actual_rate_hz=11520, channel_mask=7,
                                    segments=parts)))
    if indexed:
        rows = np.array([[120*i, 120, 500+i*10] for i in range(48)], dtype='<u8')
        (tmp_path/'capture_index.bin').write_bytes(b'ZWIDX01\0'+rows.tobytes())
    with TestClient(create_app()) as client:
        def post(endpoint, **body):
            response = client.post('/api/'+endpoint, json=body)
            assert response.status_code == 200, response.text
            return response.json()
        admin = post('users/setup', password='TwoPaths4567')['admin_token']
        post('video/source/save', admin_token=admin, source=dict(kind='csv'),
             csv_path=str(path), recording_part='*')
        layout = asdict(WaveLayout(640, 480, 320, 72, 192, 360, 256, 220, 140))
        post('waveform/profile/save', admin_token=admin, profile={'layout':layout})
        opened = post('waveform/open', detecting=True)
        batch = post('video/next', session_id=opened['session_id'], batch_frames=4)
        for r in [opened['frame']['result'], *batch['samples'], batch['result']]:
            assert r['continuity_unverified'] and r['abnormal_run_s'] == 0
            assert r['status'] == ('WARMUP' if indexed else 'UNKNOWN')
            assert r['raw_check']['quality'] == ('pending' if indexed else 'missing_index')
            signal = r['signal']
            if indexed:
                assert signal['trace_state'] == 'candidate'
                assert signal['trace_count'] == 48 and signal['trace_switches'] == 47
                assert signal['trace_fraction'] == .5
                assert signal['trace_confidence'] == 'high' and signal['trace_repeats'] == 3
                assert signal['trace_centers'] == pytest.approx([0, .12], abs=.01)
                assert signal['trace_gap'] == pytest.approx(.12, abs=.01)
            else:
                assert signal['trace_state'] == 'insufficient' and signal['trace_gap'] is None
                assert signal['trace_groups'] == 0 and signal['trace_centers'] == []
                assert signal['trace_confidence'] is None and signal['trace_repeats'] is None


def infer(positions):
    return classify(np.column_stack((positions, np.full(len(positions), 1.8))))


@pytest.mark.parametrize('cycles, grade', [(4, 'low'), (7, 'medium'), (16, 'high')])
def test_grade_tracks_support(cycles, grade):
    r = infer(np.tile([-.15, -.025, .05, .17], cycles))
    assert r['trace_groups'] == 4 and r['trace_confidence'] == grade
    assert r['trace_gaps'] == pytest.approx([.125, .075, .12])
    assert r['trace_switches'] == 4*cycles-1 and r['trace_repeats'] == 3


def test_uneven_support_noise_and_repeatability():
    rng = np.random.default_rng(2026)
    positions = np.tile([.02, .02, .02, .02, .02, -.10, .15, .15, .28, .28], 24)
    positions += rng.normal(0, .008, len(positions))
    r = infer(positions)
    assert r['trace_centers'] == pytest.approx([-.10, .02, .15, .28], abs=.006)
    assert r['trace_shares'] == pytest.approx([.1, .5, .2, .2])
    assert r['trace_confidence'] == 'high'
    # 相同分布按中心排序后变成一次性迁移，切换证据消失。
    assert infer(np.sort(positions))['trace_state'] == 'no_evidence'
    r = infer(np.r_[np.tile([-.12, 0, .12], 40), np.tile([0., .12], 120)])
    assert r['trace_groups'] == 3 and r['trace_repeats'] == 1
    assert r['trace_confidence'] == 'low'


def test_unresolved_neighbor_and_short_lived_group():
    close = infer(np.tile([-.12, .0, .012, .12], 48))
    assert close['trace_groups'] == 3
    assert close['trace_centers'] == pytest.approx([-.12, .006, .12])
    transient = infer(np.r_[np.tile([-.12, .12], 40), np.zeros(40), np.tile([-.12, .12], 40)])
    assert transient['trace_groups'] < 3
    widths = np.tile([1.6, 1.85, 1.95], 50)
    assert classify(np.c_[np.tile([-.1, 0, .1], 50), widths])['trace_state'] == 'no_evidence'


@pytest.mark.parametrize('n', [18, 48, 600])
def test_distributed_noise_and_smooth_motion(n):
    rng = np.random.default_rng(391)
    for _ in range(15):
        for positions in (rng.uniform(-.2, .2, n), rng.normal(0, .09, n),
                          .12*np.sin(np.arange(n)*rng.uniform(.1, .45)+rng.random())):
            r = infer(positions)
            assert r['trace_state'] == 'no_evidence'
            assert r['trace_groups'] == 0 and r['trace_confidence'] is None
