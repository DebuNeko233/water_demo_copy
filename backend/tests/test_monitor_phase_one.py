"""生产、复核和配置隔离。使用隔离的本地工位，绝不写入用户目录。"""
from dataclasses import asdict
import json

from fastapi.testclient import TestClient
import numpy as np
import pytest

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.waveform_algorithms import Algorithm, AlgorithmPlan, Evidence
from zhuru_wave_backend.services.waveform_detection import BaselineROI, WaveLayout, WaveSettings, WaveformDetector
from zhuru_wave_backend.services.waveform_profile import WaveProfile, export_wave_profile, read_wave_profile


LAYOUT = WaveLayout(640, 480, 320, 72, 192, 408, 256, 196, 140,
                    BaselineROI(64, 412, 512, 32))
DEV = 'local-developer-54'
SUP = 'supervisor-91'


def post(client, path, **data):
    response = client.post('/api/'+path, json=data)
    assert response.status_code == 200, response.text
    return response.json()


def setup(client):
    token = post(client, 'users/setup', password=DEV)['admin_token']
    post(client, 'users/accounts/create', username='supervisor', role='supervisor', admin_token=token, password=SUP)
    post(client, 'users/accounts/create', username='op',role='operator',password='operator-test',admin_token=token)
    post(client, 'video/source/save', admin_token=token, source={'kind':'demo'})
    post(client, 'waveform/profile/save', admin_token=token, profile={'layout':asdict(LAYOUT)})
    return token


def test_roles_restart_and_audit_paging(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        dev = setup(c)
        post(c, 'users/logout', admin_token=dev)
        assert c.post('/api/users/operations', json={'admin_token':dev}).status_code == 403
        assert c.post('/api/waveform/open', json={}).status_code == 403
        post(c, 'users/login',username='op',password='operator-test')
        sid = post(c, 'waveform/open', detecting=True)['session_id']
        assert c.post('/api/video/seek', json={'session_id':sid, 'time_s':.1}).status_code == 403
        post(c, 'video/detection/stop', session_id=sid)
        post(c, 'video/detection/start', session_id=sid)
        sup = post(c, 'users/login', username='supervisor', password=SUP)['admin_token']
        assert c.post('/api/users/login', json={'username':'supervisor','password':DEV}).status_code == 401
        assert c.post('/api/users/login', json={'username':'admin', 'password':SUP}).status_code == 401
        for path, args in [
                ('waveform/open', {'detecting':True}),
                ('video/detection/stop', {'session_id':sid}),
                ('video/detection/start', {'session_id':sid}),
                ('video/seek', {'session_id':sid, 'time_s':0}),
                ('video/stop', {'session_id':sid}),
                ('waveform/profile/save', {'profile':{}}),
                ('video/source/save', {'source':{'kind':'usb'}}),
                ('users/developer/check', {}),
                ('users/accounts/create', {'username':'a','role':'developer','password':DEV})]:
            for token in (sup, dev):
                assert c.post('/api/'+path, json={**args, 'admin_token':token}).status_code == 403
        # 换班后设备账号能接管生产员的检测，也能独立开启检测。
        assert not post(c, 'video/detection/stop', session_id=sid)['detecting']
        assert post(c, 'video/detection/start', session_id=sid)['detecting']
        sid = post(c, 'waveform/open', detecting=True)['session_id']
        assert post(c, 'video/next', session_id=sid)['detecting']
        page = post(c, 'users/operations', admin_token=sup, limit=3)
        assert page['more'] and len(page['rows']) == 3
        older = post(c, 'users/operations', admin_token=sup, before=page['rows'][-1]['id'])
        assert older['rows'][0]['id'] < page['rows'][-1]['id']
        assert any(r['action']=='开启检测' and r['role']=='operator' for r in older['rows'])
        assert all(row['status'] == 200 and row['role'] == 'supervisor' for row in page['rows'])
        assert [row['action'] for row in page['rows']] == ['开启检测', '开启检测', '停止检测']
        assert any(row['status'] == 403 and row['role'] == 'supervisor' for row in older['rows'])
        post(c, 'users/logout', admin_token=sup)
        post(c, 'users/login',username='op',password='operator-test')
        post(c, 'video/detection/stop', session_id=sid)
    with TestClient(create_app()) as c:
        assert c.app.state.user_access.role == 'anonymous'
        assert c.post('/api/users/operations', json={'admin_token':sup}).status_code == 403
        new = post(c, 'users/login', username='supervisor', password=SUP)['admin_token']
        assert len(post(c, 'users/operations', admin_token=new)['rows']) > 10
        dev2 = post(c, 'users/login', username='admin', password=DEV)['admin_token']
        post(c, 'users/developer/check', admin_token=dev2)
        assert c.post('/api/users/operations', json={'admin_token':new}).status_code == 403
        assert c.post('/api/users/developer/check', json={'admin_token':'非令牌'}).status_code == 403
    for path in (tmp_path/'users').iterdir():
        assert all(s.encode() not in path.read_bytes() for s in (SUP, DEV, sup, dev, new, dev2))


def test_retired_stream_and_disabled_trace(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        dev = setup(c)
        calls = []
        def forbidden(*args):
            calls.append(1)
            raise AssertionError('disabled algorithm executed')
        monkeypatch.setattr('zhuru_wave_backend.services.waveform_pipeline.diagnose', forbidden)
        modes = {'multi_trace':'off','contour':'off','expansion':'observe','baseline':'off'}
        profile = {'layout':asdict(LAYOUT), 'settings':{'raw_check':{'mode':'observe'},'algorithm_modes':modes}}
        post(c, 'waveform/profile/save', admin_token=dev, profile=profile)
        post(c, 'video/snapshot', admin_token=dev, time_s=0)
        sid = post(c, 'waveform/open', detecting=True)['session_id']
        assert not hasattr(c.app.state, "video_stream")
        r = post(c, 'video/next', session_id=sid)['result']
        assert r['reason'] == 'NO_DECISION_RULE' and r['status'] == 'UNKNOWN'
        assert set(r['algorithms']) == {'expansion'}
        assert r['signal']['trace_state'] == 'disabled' and not calls
        post(c, 'video/seek', admin_token=dev, session_id=sid, time_s=.4)
        for bad in ({'unknown':'off'}, {'contour':'exec'}, {'multi_trace':'decide'}):
            profile['settings']['algorithm_modes'] = bad
            assert c.post('/api/waveform/profile/save', json={
                'admin_token':dev, 'profile':profile}).status_code == 422
        assert c.get('/api/waveform/profile').json()['settings']['algorithm_modes'] == modes
        assert c.get('/api/waveform/algorithms').json()[-1]['decision_allowed'] is False


def test_observe_does_not_decide_and_settings_roundtrip(tmp_path):
    modes = {'expansion':'decide','contour':'off','baseline':'observe'}
    cfg = WaveSettings(algorithm_modes=modes, ng_hold_s=0, recover_hold_s=0)
    archive = tmp_path/'test.zip'
    export_wave_profile(WaveProfile(layout=LAYOUT, settings=cfg), archive)
    assert read_wave_profile(archive).settings.algorithm_modes == modes
    mask = np.zeros((480,640),bool)
    mask[125:390,320] = True
    mask[420:424,240:340] = True
    result = WaveformDetector(LAYOUT,cfg).process(None,0,trace_mask=mask)
    assert result['algorithms']['baseline']['hits'] == [7]
    assert not result['baseline_bad'] and result['status']=='OK' and not result['bad_regions']
    assert 'contour' not in result['algorithms']
    mask[250:300,80:100] = True
    assert WaveformDetector(LAYOUT,cfg).process(None,0,trace_mask=mask)['status']=='NG'


def test_add_remove_dependencies_and_failure_isolation():
    calls = []
    extra = Algorithm('extra','测试',('signal',),lambda i,s: calls.append(1) or Evidence((3,)))
    with pytest.raises(ValueError):
        AlgorithmPlan({}, (extra,extra))
    plan = AlgorithmPlan({}, (extra,))
    assert plan.run({},None)[0]['extra']['reason']=='INPUT_UNAVAILABLE' and not calls
    assert plan.run({'signal':{}},None)[1] == [] and calls == [1]
    assert AlgorithmPlan({'extra':'off'},(extra,)).run({'signal':{}},None)[0] == {}
    assert calls == [1]
    assert AlgorithmPlan({},()).run({},None)[3]=='NO_DECISION_RULE'
    assert AlgorithmPlan({'extra':'decide'},(extra,)).run({'signal':{}},None)[1] == [3]
    for bad in [lambda i,s: 1/0, lambda i,s: Evidence((8,)), lambda i,s: Evidence(scores=(float('nan'),))]:
        rule = Algorithm('bad','错误',(),bad)
        detector = WaveformDetector(LAYOUT,WaveSettings(recover_hold_s=0))
        detector.plan = AlgorithmPlan({'bad':'decide'}, (rule,))
        r = detector.process(None,0,trace_mask=np.ones((480,640),bool))
        assert r['status']=='UNKNOWN' and r['reason']=='ALGORITHM_ERROR'
        assert r['abnormal_run_s']==0
        json.dumps(r, allow_nan=False)


def test_global_rule_and_legacy_calibration():
    from dataclasses import replace
    from zhuru_wave_backend.services.waveform_roles import judge_roles
    mask = np.zeros((480,640),bool)
    mask[120:390,320] = True
    layout = replace(LAYOUT, baseline=None)
    cfg = WaveSettings(algorithm_modes={'contour':'off'}, recover_hold_s=0, ng_hold_s=0)
    r = WaveformDetector(layout, cfg).process(None,0,trace_mask=mask)
    assert r['status']=='OK'
    assert judge_roles(r['role_features'],cfg)[0][:2]==r['role_scores'][:2]
    explicit = replace(cfg, algorithm_modes={'baseline':'decide','expansion':'off','contour':'off'})
    r = WaveformDetector(layout, explicit).process(None,0,trace_mask=mask)
    assert r['status']=='UNKNOWN' and r['reason']=='INPUT_UNAVAILABLE'
    detector = WaveformDetector(layout,cfg)
    custom = Algorithm('global','全局判据', ('signal',),lambda i,s: Evidence(abnormal=True))
    broken = Algorithm('broken','辅助故障', (), lambda i,s: 1/0)
    detector.plan = AlgorithmPlan({'global':'decide'},(custom,broken))
    r = detector.process(None,0,trace_mask=mask,signal={})
    assert r['status']=='NG' and r['bad_regions']==[] and r['triggered_algorithms']==['global']
    assert r['algorithms']['broken']['reason']=='ALGORITHM_ERROR'


def test_secondary_failure_and_credential_separation(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        dev = setup(c)
        assert c.post('/api/users/accounts/create',json={'admin_token':dev,'username':'admin','role':'supervisor','password':DEV}).status_code==409
        def fail(*args):
            raise ArithmeticError()
        monkeypatch.setattr('zhuru_wave_backend.services.waveform_pipeline.WaveformPipeline.dual_trace', fail)
        profile = {'layout':asdict(LAYOUT), 'settings':{'algorithm_modes':{'contour':'off'}}}
        post(c, 'waveform/profile/save', admin_token=dev, profile=profile)
        r = post(c, 'waveform/open', detecting=True)['frame']['result']
        assert r['signal']['trace_state']=='error' and r['algorithms']['multi_trace']['reason']=='ALGORITHM_ERROR'
        assert r['status']=='WARMUP'
        post(c, 'users/logout', admin_token=dev)
        assert c.post('/api/waveform/open',json={'detecting':True,'admin_token':dev}).status_code==403


def test_retired_rules_require_explicit_replacement(monkeypatch):
    monkeypatch.setattr('zhuru_wave_backend.services.waveform_algorithms.RETIRED', frozenset(['retired']))
    for mode in ['observe', 'off', 'decide']:
        raw = {'settings':{'algorithm_modes':{'retired':mode, 'contour':'off'}}}
        if mode == 'decide':
            with pytest.raises(ValueError):
                WaveProfile.model_validate(raw)
        else:
            assert WaveProfile.model_validate(raw).settings.algorithm_modes == {'contour':'off'}
    with pytest.raises(ValueError):
        AlgorithmPlan({}, (Algorithm('misspelled','输入错误',('featuress',),lambda i,s: Evidence()),))
    rule = Algorithm('empty','输入无效',(),lambda i,s: Evidence(invalid=(4,)))
    assert AlgorithmPlan({'empty':'decide'},(rule,)).run({},None)[3]=='INVALID_TRACE'


def test_validation_does_not_echo_input(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        response = c.post('/api/users/setup', json={'password':'secret'})
        assert response.status_code == 422 and 'secret' not in response.text
        setup(c)
        response = c.post('/api/waveform/profile/save',json={
            'profile':{'settings':{'algorithm_modes':{'unknown':'secret'}}},'admin_token':DEV})
        assert response.status_code == 422 and 'secret' not in response.text and DEV not in response.text
