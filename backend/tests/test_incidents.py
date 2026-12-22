"""第四阶段，复用真实 FastAPI 权限、逐帧判定及录制数据。"""
import base64
import json
import time
from types import SimpleNamespace

import cv2
from fastapi.testclient import TestClient
import numpy as np
import pytest

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.incident_store import IncidentStore
from zhuru_wave_backend.services.raw_signal_simulation import generate
from test_live_acquisition import configure


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    monkeypatch.delenv('ZV_INCIDENT_ARCHIVE', raising=False)
    return tmp_path


def play(client, case='intermittent', kind='demo'):
    token, post = configure(client, kind)
    post('video/source/save', admin_token=token,
         source=dict(kind=kind, demo_case=case, raw_window_s=.08))
    opened = post('waveform/open', detecting=True)
    return token, post, opened['session_id']


def run_file(client, post, sid):
    seen = []
    for _ in range(26):
        packet = post('video/next', session_id=sid, batch_frames=6)
        if packet['ended']:
            break
        seen.extend(packet.get('samples', []))
        seen.append(packet['result'])
    client.app.state.incidents.jobs.join()
    return seen


def test_batch_event_matches_first_ng_and_synchronized_samples(root):
    with TestClient(create_app()) as client:
        token, post, sid = play(client)
        results = run_file(client, post, sid)
        ng = [r for r in results if r['status']=='NG']
        assert len(ng)>20 and results[-1]['status']=='OK'
        page = post('incidents/list', admin_token=token)
        event, = page['rows']
        assert event['outcome']=='recovered' and event['evidence']=='complete'
        assert event['duration']>1 and not page['failed']
        query = dict(id=event['id'], admin_token=token)
        detail = post('incidents/detail', **query)
        assert detail['frame']==ng[0]['frame_index'] and detail['regions']==[7]
        assert detail['rules']['baseline']['version'] and detail['version']
        assert detail['reports']['baseline']['triggered']
        assert '开启检测' in {r['action'] for r in detail['operations']}
        assert detail['images']['original'] != detail['images']['annotated']
        display = detail['display']
        assert display['format'] == 'xy-f32le-link-v1' and display['protect_crossings']
        assert display['sample_rate'] == pytest.approx(20000)
        assert not detail['reconstructed'] and detail['baseline_bad']
        assert detail['layout']['width'] == 640
        assert any(batch['steps'] for batch in display['batches'])
        original = cv2.imdecode(np.frombuffer(base64.b64decode(detail['images']['original']), np.uint8), 1)
        assert original.shape==(480,640,3) and original[:,:,1].any()
        wave = detail['wave']
        lo, hi = wave['geometry']
        assert lo == ng[0]['signal']['geometry_start']
        assert lo-wave['first']==5000 and wave['count']==hi-lo+10000
        raw = generate('intermittent',42,6.,20000)
        for start, mode in [(0,'xy'),(5000,'split')]:
            point = post('incidents/view', **query, start=start, count=32, cursor=7, mode=mode)
            assert point['sample']==wave['first']+start+7 and point['count']==32
            assert point['display']['format'].endswith('-v1')
            np.testing.assert_allclose([point['t'],point['scan'],point['beam']], raw[point['sample']])
        assert str(root) not in json.dumps(detail) and token not in json.dumps(detail)

        # 模拟没有数值快照的旧档，校验仅重绘判定窗，原 PNG 和索引均可继续读取。
        store = client.app.state.incidents
        with store.connection() as db:
            row = db.execute('SELECT assets, info FROM incidents').fetchone()
            assets, info = json.loads(row['assets']), json.loads(row['info'])
            del assets['scope'], info['active_layout'], info['baseline_bad']
            db.execute('UPDATE incidents SET assets=?, info=?', (json.dumps(assets), json.dumps(info)))
        old = post('incidents/detail', **query)
        assert old['reconstructed'] and old['images'] == detail['images']
        assert old['display']['end'] == hi-lo and old['display']['protect_crossings']
        assert old['display']['bounds'] == display['bounds'] and old['baseline_bad']
        assert old['layout'] == info['profile']['layout']
        assert old['evidence'] == 'complete'
        with store.connection() as db:
            del assets['wave']
            db.execute('UPDATE incidents SET assets=?', (json.dumps(assets),))
        png = post('incidents/detail', **query)
        assert png['display'] is None and png['images'] == detail['images']


def test_reader_boundaries_and_stale_login(root):
    with TestClient(create_app()) as client:
        token, post, sid = play(client)
        run_file(client, post, sid)
        post('users/accounts/create', username='supervisor', role='supervisor', admin_token=token, password='incident-reader')
        post('users/logout', admin_token=token)
        for path in ('list','detail','view'):
            data = {} if path=='list' else {'id':1}
            for invalid in ('operator',token):
                r = client.post('/api/incidents/'+path,json=dict(data,admin_token=invalid))
                assert r.status_code==403 and 'images' not in r.text
        key = post('users/login', username='supervisor',password='incident-reader')['admin_token']
        query = dict(id=1,admin_token=key)
        assert post('incidents/list',admin_token=key)['rows']
        assert post('incidents/detail', **query)['images']
        assert post('incidents/view', **query)['display']
        for change, status in [({'id':2},404),({'id':-1},422),({'id':'../foo'},422),
                               ({'path':'elsewhere'},422),({'start':11600},422),
                               ({'count':1000001},422),({'count':1,'cursor':1},422),
                               ({'id':True},422),({'mode':'export'},422)]:
            assert client.post('/api/incidents/view',json={**query, **change}).status_code==status
        post('users/logout',admin_token=key)
        assert client.post('/api/incidents/detail',json=query).status_code==403


def test_restart_partial_and_read_only_history(root,monkeypatch):
    with TestClient(create_app()) as client:
        token, post, sid = play(client)
        run_file(client, post, sid)
        store = client.app.state.incidents
        with store.connection() as db:
            db.execute("UPDATE incidents SET outcome='active',ended=NULL,duration=NULL,evidence='writing'")
        next(store.root.glob('*.original')).unlink()
        next(store.root.glob('*.scope')).write_bytes(b'corrupt')
        wave = next(store.root.glob('*.wave'))
        data = wave.read_bytes()
        wave.write_bytes(b'x'+data[1:])
    monkeypatch.setenv('ZV_INCIDENT_ARCHIVE','0')
    with TestClient(create_app()) as client:
        token = client.post('/api/users/login',json={'username':'admin', 'password':'phase-two-test'}).json()['admin_token']
        args = dict(admin_token=token)
        page = client.post('/api/incidents/list',json=args).json()
        assert not page['enabled'] and page['rows'][0]['outcome']=='interrupted'
        item = client.post('/api/incidents/detail',json=dict(args,id=1)).json()
        assert item['evidence']=='partial' and item['wave'] is None
        assert item['display'] is None
        assert set(item['images'])=={'annotated'}
        assert client.post('/api/incidents/view',json=dict(args,id=1)).status_code==404
        sid = client.post('/api/waveform/open',json={'detecting':True}).json()['session_id']
        for _ in range(14):
            client.post('/api/video/next',json={'session_id':sid,'batch_frames':6})
        assert len(client.app.state.incidents.page(None,20)['rows'])==1


def test_live_background_archives_without_frame_requests(root):
    with TestClient(create_app()) as client:
        token, post, sid = play(client, kind='live_demo')
        store = client.app.state.incidents
        deadline = time.monotonic()+7
        while time.monotonic()<deadline:
            rows = store.page(None,2)['rows']
            if rows and rows[0]['outcome']=='recovered':
                break
            time.sleep(.04)
        event, = rows
        assert event['outcome']=='recovered' and event['evidence']=='complete'
        wave = post('incidents/detail',id=event['id'],admin_token=token)['wave']
        assert wave['geometry'][0]-wave['first']==5000
        assert wave['count']==11600
        assert post('waveform/acquisition/status',session_id=sid)['detecting']


def test_failed_disk_does_not_change_detection(root, monkeypatch):
    def full(*args):
        raise OSError('full')
    monkeypatch.setattr(IncidentStore, '_write', full)
    with TestClient(create_app()) as client:
        token, post, sid = play(client)
        frames = run_file(client,post,sid)
        assert any(f['status']=='NG' for f in frames) and frames[-1]['status']=='OK'
        page = post('incidents/list',admin_token=token)
        assert page['failed'] and page['rows'][0]['evidence']=='partial'
        assert page['rows'][0]['outcome']=='recovered'


def test_stopping_and_restarting_creates_separate_events(root):
    with TestClient(create_app()) as client:
        token, post, sid = play(client,'baseline_down')
        for _ in range(2):
            post('video/detection/start',session_id=sid)
            post('video/next',session_id=sid,batch_frames=2)
            for _ in range(3):
                assert post('video/next',session_id=sid,batch_frames=6)['result']['status']=='NG'
            post('video/detection/stop',session_id=sid)
        client.app.state.incidents.jobs.join()
        first = post('incidents/list',admin_token=token,limit=1)
        assert first['more'] and first['rows'][0]['outcome']=='interrupted'
        older = post('incidents/list',admin_token=token,before=first['rows'][0]['id'])
        assert len(older['rows'])==1 and not older['more']


def test_gap_or_stop_never_bridges_live_tail(root):
    from zhuru_wave_backend.services.incident_capture import IncidentCapture
    from zhuru_wave_backend.services.live_wave_capture import LiveWaveCapture
    from zhuru_wave_backend.services.video_source import VideoSourceSettings
    from zhuru_wave_backend.services.waveform_detection import WaveformDetector, WaveSettings
    from test_live_acquisition import signal, WaveLayout, BaselineROI
    store=IncidentStore(root/'incidents')
    tracker=IncidentCapture(store)
    cap=LiveWaveCapture(VideoSourceSettings(kind='live_demo',raw_window_s=.08),start=False)
    detector=WaveformDetector(WaveLayout(640,480,320,72,192,408,256,196,140,
                                         BaselineROI(64,412,512,32)),WaveSettings())
    try:
        for i in [0,1,3]:
            cap.accept(signal(i),cap.reader.stats())
            result=detector.process(None,i*.04,trace_mask=cap.pipeline.trace)
            result.update(status='NG' if i==1 else 'UNKNOWN',frame_index=i,signal=cap.summary)
            result['active_layout'] = dict(vars(detector.layout), top_y=64, baseline=None)
            tracker.observe('live_demo',cap,detector,result,None,True)
        store.jobs.join()
        event,=store.page(None,5)['rows']
        assert event['outcome']=='interrupted' and event['evidence']=='partial'
        assert store.view(1,0,2000,'split',0)['count']==800
        item = store.detail(1, SimpleNamespace(near=lambda _: []))
        assert item['layout']['top_y'] == 64 and item['display']['protect_crossings']
        assert store.reserved==0
    finally:
        cap.release()
        store.shutdown()
