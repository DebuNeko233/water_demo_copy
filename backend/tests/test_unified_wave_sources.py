"""Raw sources must use the existing calibration, replay and seven-region detector."""
from dataclasses import asdict

import numpy as np
from fastapi.testclient import TestClient
from account_client import sign_in

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.raw_signal_detection import write_csv
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.waveform_detection import WaveLayout, BaselineROI
from zhuru_wave_backend.services.waveform_roles import learn_role_reference

LAYOUT = WaveLayout(640, 480, 320, 72, 192, 360, 256, 220, 140,
                    BaselineROI(64, 409, 512, 32))


def post(client, path, body):
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_same_workflow_normal_reference_alarm_recovery_and_source_change(monkeypatch, tmp_path):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        token = post(c, '/api/users/setup', {'password': 'UnifiedWave123'})['admin_token']
        source = {'kind': 'demo'}
        save = lambda value: post(c, '/api/video/source/save', {'admin_token': token, 'source': value})
        save(source)
        assert c.post('/api/video/source/save', json={'admin_token': 'bad', 'source': source}).status_code == 403
        # 暂停预览须先通过开发者校验，之后才能检查未标定的工位。
        assert c.post('/api/waveform/open', json={}).status_code == 403
        assert c.post('/api/waveform/open', json={'admin_token': token}).status_code == 422
        snap = post(c, '/api/video/snapshot', {'admin_token': token, 'time_s': 1.2})
        assert (snap['width'], snap['height'], snap['time_s'], snap['duration_s']) == (640, 480, 1.2, 6.)
        profile = {'layout': asdict(LAYOUT), 'settings': {'raw_check': {'mode': 'observe'}}}
        post(c, '/api/waveform/profile/save', {'admin_token': token, 'profile': profile})
        opened = post(c, '/api/waveform/open', {'admin_token': token})
        assert not opened['is_live'] and opened['source_kind'] == 'demo'
        sid = opened['session_id']
        assert opened['frame']['result']['status'] == 'PAUSED'
        post(c, '/api/video/detection/start', {'session_id': sid})
        # 覆盖5秒正常动态；旧演示轮廓在1.6秒片段中尚未覆盖完整正常范围。
        samples = [post(c, '/api/video/next', {'session_id': sid})['result'] for _ in range(150)]
        assert all(r['reason'] == 'REFERENCE_REQUIRED' for r in samples)
        assert all(len(r['entropy']) == 6 and len(r['symmetry']) == 3 for r in samples)
        assert all(r['baseline_pixels'] == 0 for r in samples)
        profile['settings']['role_reference'] = learn_role_reference([r['role_features'] for r in samples])
        assert all(r['role_detection'] for r in samples)
        assert all(r['role_scores'][:2] == [0, 0] for r in samples)
        post(c, '/api/waveform/profile/save', {'admin_token': token, 'profile': profile})
        assert c.post('/api/video/next', json={'session_id': sid}).status_code == 409
        # Scenario changes keep reference coordinates and thresholds; no separate detector.
        saved = save({'kind': 'demo', 'demo_case': 'intermittent'})
        assert not saved['reference_invalidated']
        opened = post(c, '/api/waveform/open', {'detecting': True})
        sid = opened['session_id']
        frames = [opened['frame']]
        for _ in range(179):
            frames.append(post(c, '/api/video/next', {'session_id': sid}))
        assert frames[30]['result']['status'] == 'OK'
        assert frames[90]['result']['status'] == 'NG'
        assert frames[90]['result']['baseline_bad']
        assert frames[168]['result']['status'] == 'OK'
        assert post(c, '/api/video/next', {'session_id': sid})['ended']
        sought = post(c, '/api/video/seek', {'admin_token':token,'session_id': sid, 'time_s': 0})
        assert sought['time_s'] == 0 and len(sought['result']['history']) == 1
        post(c, '/api/video/detection/stop', {'session_id': sid})
        assert post(c, '/api/video/next', {'session_id': sid})['result']['status'] == 'PAUSED'
        assert save({'kind': 'demo', 'scan_max': 4})['reference_invalidated']
        assert c.get('/api/waveform/profile').json()['settings']['entropy_ranges'] == []
        assert c.get('/api/waveform/profile').json()['settings']['role_reference'] == []
        assert c.get('/api/waveform/profile').json()['layout'] == asdict(LAYOUT)


def test_import_preview_is_read_only_and_detection_includes_first_sample():
    with TestClient(create_app()) as c:
        token = post(c, '/api/users/setup', {'password': 'UnifiedWave123'})['admin_token']
        auth = {'admin_token': token}
        post(c, '/api/video/source/save', {**auth, 'source': {'kind': 'csv'},
                                         'csv_text': write_csv(generate(duration=1))})
        original = c.get('/api/waveform/profile').json()
        assert original['layout'] is None
        assert c.post('/api/waveform/open', json={'detecting': False}).status_code == 403
        opened = post(c, '/api/waveform/open', {**auth, 'detecting': False})
        sid = {'session_id': opened['session_id']}
        preview = opened['frame']
        assert not opened['detecting'] and preview['time_s'] == 0 and opened['duration_s'] == 1
        assert preview['display']['batches'] and preview['result']['active_layout']['baseline']
        assert preview['result']['status'] == 'PAUSED' and preview['result']['history'] == []
        assert 'raw_check' not in preview['result'] and 'alarm_id' not in preview
        assert c.get('/api/waveform/profile').json() == original

        post(c, '/api/video/detection/start', sid)
        first = post(c, '/api/video/next', sid)
        assert first['detecting'] and first['frame_index'] == 0
        assert first['result']['signal']['start_index'] == 0 and first['result']['raw_check']
        assert first['display']['batches'] == preview['display']['batches']
        post(c, '/api/video/detection/start', sid)
        second = post(c, '/api/video/next', sid)
        assert second['frame_index'] == 1
        assert second['result']['signal']['start_index'] == first['result']['signal']['samples']
        post(c, '/api/video/detection/stop', sid)
        moved = post(c, '/api/video/seek', {**sid, **auth, 'time_s': .5})
        post(c, '/api/video/detection/start', sid)
        assert post(c, '/api/video/next', sid)['frame_index'] == moved['frame_index'] + 1


def test_unmarked_import_can_preview_but_cannot_bypass_manual_calibration():
    with TestClient(create_app()) as c:
        auth = post(c, '/api/users/setup', {'password': 'UnifiedWave123'})
        token = {'admin_token': auth['admin_token']}
        post(c, '/api/video/source/save', {**token, 'source': {'kind': 'csv'},
                                         'csv_text': write_csv(generate(duration=1))})
        for cfg in ({'track_points': False}, {'raw_check': {'mode': 'observe'}}, {'raw_check': {'mode': 'off'}}):
            post(c, '/api/waveform/profile/save', {**token, 'profile': {'settings': cfg}})
            opened = post(c, '/api/waveform/open', token)
            sid = {'session_id': opened['session_id']}
            assert opened['frame']['display']['batches']
            assert c.post('/api/video/detection/start', json=sid).status_code == 422
            assert not post(c, '/api/video/next', sid)['detecting']
            assert c.post('/api/waveform/open', json={'detecting': True}).status_code == 422


def test_import_atomicity_restart_and_mapping(monkeypatch, tmp_path):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    csv = write_csv(generate(duration=1))
    with TestClient(create_app()) as c:
        token = post(c, '/api/users/setup', {'password': 'UnifiedWave123'})['admin_token']
        req = {'admin_token': token, 'source': {'kind': 'csv'}, 'csv_text': csv}
        saved = post(c, '/api/video/source/save', req)['source']
        first = post(c, '/api/video/snapshot', {'admin_token': token})
        req['csv_text'] = 'invalid CSV'
        assert c.post('/api/video/source/save', json=req).status_code == 422
        assert post(c, '/api/video/source/config', {'admin_token': token}) == saved
        assert post(c, '/api/video/snapshot', {'admin_token': token}) == first
        assert c.post('/api/video/source/save', json={'admin_token': token, 'source': {**saved, 'scan_channel': 'X2'}}).status_code == 422
        assert c.post('/api/video/source/save', json={'admin_token': token, 'source': {**saved, 'raw_id': '../bad'}}).status_code == 422
        assert c.post('/api/video/source/save', json={'admin_token': token, 'source': {**saved, 'beam_max': -.2}}).status_code == 422
        post(c, '/api/waveform/profile/save', {'admin_token': token, 'profile': {'layout': asdict(LAYOUT)}})
    with TestClient(create_app()) as c:
        sign_in(c,'UnifiedWave123')
        opened = post(c, '/api/waveform/open', {'detecting': True})
        assert opened['source_kind'] == 'csv' and opened['duration_s'] == 1
        assert opened['frame']['display']['batches']


def test_collector_units_and_unknown_continuity_use_same_regions(monkeypatch, tmp_path):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    data = generate(duration=1)[:2000]
    text = ('meta_key,meta_value,sample_index,X1,Y1\nformat,zhuru-wave-v1,,,\n'
            'sample_rate_hz,20000,,,\nchannel_count,2,,,\nchannel_names,X1|Y1,,,\n'
            'amplitude_unit,mV,,,\nsynchronized,true,,,\nsource,zwraw-v1,,,\noriginal_start_index,0,,,\n')
    text += '\n'.join(f',,{i},{x*1000},{y*1000}' for i, (_, x, y) in enumerate(data))
    with TestClient(create_app()) as c:
        token = post(c, '/api/users/setup', {'password': 'UnifiedWave123'})['admin_token']
        source = post(c, '/api/video/source/save', {'admin_token': token, 'source': {'kind': 'csv'}, 'csv_text': text})['source']
        capture = RawWaveCapture(VideoSourceSettings(**source))
        np.testing.assert_allclose(capture.data, data)
        assert capture.continuity_unverified
        post(c, '/api/waveform/profile/save', {'admin_token': token, 'profile': {
            'layout': asdict(LAYOUT), 'settings': {'raw_check': {'mode': 'observe'}, 'entropy_ranges': [[0, 1]]*6, 'ng_hold_s': 0, 'recover_hold_s': 0}}})
        session = post(c, '/api/waveform/open', {'detecting': True})
        result = session['frame']['result']
        assert not session['is_live'] and abs(session['duration_s']-.1) < 1e-9
        assert result['continuity_unverified'] and result['raw_check']['mode'] == 'observe'
        assert result['status'] == 'UNKNOWN' and result['reason'] == 'REFERENCE_REQUIRED'
        assert len(result['entropy']) == 6  # 空扩展框允许无熵值，不影响连续性判定。
        assert len(result['symmetry']) == 3 and result['baseline_pixels'] == 0
        assert '连续性' in c.get('/api/video/source').json()['notice']


def test_fixed_mapping_deterministic_seek_and_no_auto_scale():
    normal = RawWaveCapture(VideoSourceSettings(kind='demo'))
    assert normal.seek(30)
    first = normal.read()[1]
    normal.seek(30)
    np.testing.assert_array_equal(first, normal.read()[1])
    # With the same range, the known simulated baseline decrease moves DOWN.
    baseline = RawWaveCapture(VideoSourceSettings(kind='demo', demo_case='baseline_down'))
    baseline.seek(30)
    down = baseline.read()[1]
    assert np.count_nonzero(first[409:441, :, 1]) == 0
    assert np.count_nonzero(down[409:441, :, 1]) > 100
    normal.release()
    assert normal.read() == (False, None)
