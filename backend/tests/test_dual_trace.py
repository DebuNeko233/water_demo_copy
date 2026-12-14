"""双轨迹提示的合成对照与录制回放，不把现场未知数据标成真值。"""
from dataclasses import asdict
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from sample_backend.main import create_app
from sample_backend.services.collector_recording import HEADER
from sample_backend.services.dual_trace import classify, contours, diagnose
from sample_backend.services.raw_signal_simulation import SCENARIOS
from sample_backend.services.raw_wave_capture import RawWaveCapture
from sample_backend.services.video_source import VideoSourceSettings
from sample_backend.services.waveform_detection import WaveLayout


@pytest.mark.parametrize('rate', [10000, 20000, 40000])
@pytest.mark.parametrize('seed', [42, 3407, 2026])
def test_all_scenarios(seed, rate):
    for scenario in SCENARIOS:
        cap = RawWaveCapture(VideoSourceSettings(kind='demo', demo_case=scenario.key,
                                                 demo_sample_rate=rate, demo_seed=seed))
        try:
            for tick in range(12):
                r = diagnose(cap.pipeline, tick)
                if scenario.key == 'dual_trace':
                    assert r['trace_state'] == 'candidate'
                    assert r['trace_gap'] == pytest.approx(.15, abs=.015)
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


def test_frame_seek_and_window_invariance():
    observed = []
    for width in [.02, .04, .5, 2.]:
        source = VideoSourceSettings(kind='demo', demo_case='dual_trace', raw_window_s=width)
        cap = RawWaveCapture(source)
        for _ in range(2):
            assert cap.set(cv2.CAP_PROP_POS_FRAMES, round(.8*cap.fps))
            assert cap.advance()
            assert cap.summary['trace_begin_s'] == .5 and cap.summary['trace_end_s'] == 1.
            observed.append({k:v for k,v in cap.summary.items() if k.startswith('trace_')})
        cap.release()
    assert all(r == observed[0] for r in observed)


@pytest.mark.parametrize('indexed', [True, False])
def test_api_session_split_preserves_unknown(tmp_path, monkeypatch, indexed):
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
            assert r['status'] == 'UNKNOWN' and r['abnormal_run_s'] == 0
            signal = r['signal']
            if indexed:
                assert signal['trace_state'] == 'candidate'
                assert signal['trace_count'] == 48 and signal['trace_switches'] == 47
                assert signal['trace_fraction'] == .5
                assert signal['trace_gap'] == pytest.approx(.12, abs=.01)
            else:
                assert signal['trace_state'] == 'insufficient' and signal['trace_gap'] is None
