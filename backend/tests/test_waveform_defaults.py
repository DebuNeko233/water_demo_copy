"""通过原 CSV/API/七区流程验证模拟默认值，保留已有配置与未知状态语义。"""
import sys
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient
from account_client import sign_in

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.waveform_profile import WaveProfile, read_wave_profile, export_wave_profile
from zhuru_wave_backend.services.waveform_defaults import simulation_defaults

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'/'calibration'))
from cases import Case, generate  # noqa: E402
from calibrate import capture  # noqa: E402


def post(client, path, body):
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_defaults_original_csv_workflow_and_archive(monkeypatch, tmp_path):
    cv2.setNumThreads(1)
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path/'app'))
    csv = tmp_path/'baseline.csv'
    data = generate(Case('api', 'regression', 2026, duration=4.,
                         fault='baseline_down', severity=.06, start=1., end=2.))
    np.savetxt(csv, data, delimiter=',', header='time_s,scan,beam', comments='', fmt='%.10g')
    with TestClient(create_app()) as client:
        token = post(client, '/api/users/setup', {'password': 'DefaultCheck123'})['admin_token']
        before = client.get('/api/waveform/profile').json()
        preset = client.get('/api/waveform/profile/defaults').json()
        assert preset['profile']['settings']['role_detection']
        assert before['settings']['raw_check']['mode'] == 'decide'
        assert preset['profile']['settings']['raw_check']['mode'] == 'decide'
        # 本测试验证旧七区 40 ms 窗口的逐帧判定，显式切回七区。
        preset['profile']['settings']['raw_check']['mode'] = 'observe'
        assert client.get('/api/waveform/profile').json() == before  # 读取不覆盖用户设置。
        assert client.post('/api/waveform/profile/save', json={
            'admin_token': 'wrong', 'profile': preset['profile']}).status_code == 403
        source = post(client, '/api/video/source/save', {'admin_token': token,
                       'source': {'kind': 'csv', 'raw_window_s': .5}, 'csv_path': str(csv)})['source']
        # 与设置中的默认值按钮一致：原接口先保存显示参数，再保存配套区域和阈值。
        saved = post(client, '/api/video/source/save', {'admin_token': token,
                     'source': {**source, **preset['display']}})
        assert saved['reference_invalidated']
        post(client, '/api/waveform/profile/save', {'admin_token': token, 'profile': preset['profile']})
        session = post(client, '/api/waveform/open', {'detecting': True})
        results = [session['frame']['result']]
        for _ in range(119):
            results.append(post(client, '/api/video/next', {'session_id': session['session_id']})['result'])
        # 正常扫描相位边界可短暂 WARMUP，但不得误报 NG；不挑某一帧代替整段验证。
        assert any(r['status'] == 'OK' for r in results[8:24])
        assert all(r['status'] in ('OK', 'WARMUP') for r in results[8:24])
        assert results[36]['status'] == 'NG' and results[36]['baseline_bad']
        assert any(r['status'] == 'OK' for r in results[72:])
        assert all(r['status'] in ('OK', 'WARMUP') for r in results[72:])
        exported = tmp_path/'preset.zip'
        export_wave_profile(WaveProfile.model_validate(preset['profile']), exported)
        assert read_wave_profile(exported).model_dump(mode='json') == preset['profile']
        # 之后修改窗长仍必须清除参考，预设不应绕过现有失效规则。
        post(client, '/api/video/source/save', {'admin_token': token,
             'source': {**saved['source'], 'raw_window_s': .08}})
        assert client.get('/api/waveform/profile').json()['settings']['entropy_ranges'] == []
        assert client.get('/api/waveform/profile').json()['settings']['role_reference'] == []
    with TestClient(create_app()) as client:
        sign_in(client,'DefaultCheck123')
        assert client.get('/api/waveform/profile').json()['settings']['entropy_ranges'] == []
        assert client.get('/api/waveform/profile').json()['settings']['role_reference'] == []


def test_preset_does_not_misreport_signal_loss_as_normal():
    from zhuru_wave_backend.services.waveform_detection import WaveformDetector
    cv2.setNumThreads(1)
    preset = simulation_defaults()['profile']
    cap = capture(generate(Case('loss', 'regression', 2027, duration=3.,
                               fault='signal_loss', severity=1., start=1., end=2.)))
    detector = WaveformDetector(preset.layout, preset.settings)
    results = [detector.process(cap.read()[1], i/cap.fps) for i in range(cap.frame_count)]
    assert results[15]['status'] == 'OK'
    assert all(r['status'] == 'UNKNOWN' and r['reason'] == 'INVALID_TRACE' for r in results[31:59])
    assert results[78]['status'] == 'OK'


def test_side_only_simulation_does_not_move_baseline():
    from zhuru_wave_backend.services.waveform_detection import WaveformDetector
    cv2.setNumThreads(1)
    preset = simulation_defaults()['profile']
    cap = capture(generate(Case('side-only', 'regression', 2028, duration=3.,
                               fault='side_dent', severity=.16, start=1., end=2.)))
    detector = WaveformDetector(preset.layout, preset.settings)
    results = [detector.process(cap.read()[1], i/cap.fps) for i in range(cap.frame_count)]
    assert all(not r['baseline_bad'] for r in results)
    # 不能靠第7框替代侧边检测。最终默认值应由第4框识别这个右侧凹陷。
    assert any(r['status'] == 'NG' and 4 in r['bad_regions'] for r in results[30:49])
