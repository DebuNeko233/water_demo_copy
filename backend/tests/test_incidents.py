"""第四阶段，复用真实 FastAPI 权限、逐帧判定及录制数据。"""
import json
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
import numpy as np
import pytest

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.recording_bundle import read_event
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
        assert detail['can_view_rules'] and detail['rules']['baseline']['version'] and detail['version']
        assert all('区域' not in item['title'] for item in detail['rules'].values())
        assert all('区域' not in title for title in detail['hits'])
        assert detail['reports']['baseline']['triggered']
        assert '开启检测' in {r['action'] for r in detail['operations']}
        assert 'images' not in detail
        display = detail['display']
        assert display['format'] == 'xy-f32le-link-v1' and display['protect_crossings']
        assert display['sample_rate'] == pytest.approx(20000)
        assert not detail['reconstructed'] and detail['baseline_bad']
        assert detail['layout']['width'] == 640
        assert any(batch['steps'] for batch in display['batches'])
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

        store = client.app.state.incidents
        bundle, = store.root.glob('*.tar.zst')
        assert not any(p.suffix in ('.original', '.annotated', '.wave', '.scope', '.tmp') for p in store.root.iterdir())
        sample_bytes, snapshot = read_event(bundle.read_bytes(), detail=True)
        assert snapshot == display
        opened = post('recordings/open', admin_token=token, selected=str(bundle))
        assert opened['frames'] == wave['count'] and opened['recorded_scale']
        samples = client.app.state.playback.read(opened['handle'], 0, wave['count'])[0]
        np.testing.assert_array_equal(samples, raw[wave['first']:wave['first']+wave['count'],1:].astype('<f4'))
        preview = post('video/source/recording-info', admin_token=token, path=str(bundle))
        assert preview['mapping']['scan_channel'] == 'X1'
        post('video/source/save', admin_token=token, source=dict(kind='csv',raw_window_s=.08),
             csv_path=str(bundle))
        assert post('video/snapshot', admin_token=token)['display']['batches']

        # 历史记录没有快照时仍可从原数值重建。
        assets = {'wave': store._write(bundle.name.split('.')[0], 'wave', sample_bytes)}
        with store.connection() as db:
            row = db.execute('SELECT assets, info FROM incidents').fetchone()
            info = json.loads(row['info'])
            del info['active_layout'], info['baseline_bad']
            db.execute('UPDATE incidents SET assets=?, info=?', (json.dumps(assets), json.dumps(info)))
        old = post('incidents/detail', **query)
        assert old['reconstructed'] and 'images' not in old
        assert old['display']['end'] == hi-lo and old['display']['protect_crossings']
        assert old['display']['bounds'] == display['bounds'] and old['baseline_bad']
        assert old['layout'] == info['profile']['layout']
        assert old['evidence'] == 'complete'
        with store.connection() as db:
            del assets['wave']
            db.execute('UPDATE incidents SET assets=?', (json.dumps(assets),))
        empty = post('incidents/detail', **query)
        assert empty['display'] is None and 'images' not in empty


def test_reader_boundaries_and_stale_login(root):
    with TestClient(create_app()) as client:
        token, post, sid = play(client)
        run_file(client, post, sid)
        post('users/accounts/create', username='supervisor', role='supervisor', admin_token=token, password='incident-reader')
        post('users/logout', admin_token=token)
        for path in ('list','detail','view','replay'):
            data = {} if path=='list' else {'id':1}
            for invalid in ('operator',token):
                r = client.post('/api/incidents/'+path,json=dict(data,admin_token=invalid))
                assert r.status_code==403 and 'images' not in r.text
        key = post('users/login', username='supervisor',password='incident-reader')['admin_token']
        query = dict(id=1,admin_token=key)
        assert post('incidents/list',admin_token=key)['rows']
        detail = post('incidents/detail', **query)
        assert detail['display'] and detail['hits'] and detail['regions'] == [7]
        assert not detail['can_view_rules']
        assert not any(detail[key] for key in ('rules', 'reports', 'raw_check', 'reference',
                                               'version', 'pairs', 'baseline_pixels'))
        assert post('incidents/view', **query)['display']
        assert post('incidents/replay', **query)['frames']
        assert client.post('/api/incidents/replay',json={**query,'path':'elsewhere'}).status_code==422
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
        wave = next(store.root.glob('*.tar.zst'))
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
        assert 'images' not in item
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
        post('video/detection/stop', session_id=sid)
        store.jobs.join()
        frames = post('incidents/replay', id=event['id'], admin_token=token)['frames']
        assert frames[0]['time'] < 0 < frames[-1]['time']
        assert any(f['time'] == 0 and f['ng'] for f in frames)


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
            tracker.observe('live_demo',cap,detector,result,True)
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


def test_two_background_workers_and_shutdown_drain(root, monkeypatch):
    from threading import Lock, Event, current_thread
    store = IncidentStore(root/'incidents')
    release, both = Event(), Event()
    lock, names, done = Lock(), set(), []

    def save(n):
        with lock:
            names.add(current_thread().name)
            if len(names) == 2:
                both.set()
        release.wait(5)
        with lock:
            done.append(n)

    monkeypatch.setattr(store, 'save_wave', save)
    try:
        for n in range(6):
            assert store._submit(store.save_wave, n)
        assert both.wait(3) and not done
    finally:
        release.set()
        store.shutdown()
    assert sorted(done) == list(range(6)) and len(names) == 2
    assert all(name.startswith('incident-zstd') for name in names)
    assert not store.failed


def test_bundle_rejects_bad_names_links_truncation_and_large_output(root, monkeypatch):
    import io
    import tarfile
    import zstandard
    from zhuru_wave_backend.services import recording_bundle as bundle
    pack = zstandard.ZstdCompressor(write_checksum=True).compress
    path = root/'external.zst'
    for name in ['../outside', '/outside', 'part_0001.zwraw', 'file.exe', 'metadata.json']:
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as archive:
            archive.addfile(tarfile.TarInfo('metadata.json'))
            extra = tarfile.TarInfo(name)
            if name.endswith('zwraw'):
                extra.type = tarfile.SYMTYPE
                extra.linkname = 'metadata.json'
            archive.addfile(extra)
        path.write_bytes(pack(data.getvalue()))
        with pytest.raises(ValueError), bundle.recording_path(path):
            pytest.fail('unsafe archive')
    raw = b'ZWRAW01\0' + bytes(600)
    path.write_bytes(pack(raw))
    with bundle.recording_path(path) as selected:
        from pathlib import Path
        temporary = Path(selected)
        assert temporary.read_bytes() == raw
    assert not temporary.exists()
    for bad in (pack(raw)[:-1], pack(raw)+b'rubbish', b'invalid'):
        path.write_bytes(bad)
        with pytest.raises(ValueError), bundle.recording_path(path):
            pytest.fail('corrupt archive')
    monkeypatch.setattr(bundle, 'MAX_IMPORT', 256)
    path.write_bytes(pack(raw))
    with pytest.raises(ValueError), bundle.recording_path(path):
        pytest.fail('oversize archive')


def test_monitor_keyframe_is_the_archived_frame_even_inside_a_batch(root):
    with TestClient(create_app()) as client:
        token, post, sid = play(client)
        view = dict(level=3, bounds=[-3.2, 3.1, -.3, 2.5], previous=[-3., 3., 0., 2.],
                    checked=0, end=0, min_height=.05, fitted_ratio=2.12)
        for _ in range(30):
            frame = post('video/next', session_id=sid, batch_frames=6, scope_view=view)
            assert not frame['ended']
            assert not any(row['status'] == 'NG' for row in frame['samples'])
            if frame['result']['status'] == 'NG':
                break
        display = frame['display']
        assert display['reset'] and display['capture']['view'] == view
        assert display['protect_crossings'] and display['batches']
        assert display['begin'] < display['end'] == display['batches'][-1]['stop']
        # 继续播放且改用别的拟合档位，不能改动首帧。
        resumed = post('video/next', session_id=sid, scope_view={'level': 0})
        assert resumed['frame_index'] == frame['frame_index'] + 1
        assert 'capture' not in resumed['display']
        client.app.state.incidents.jobs.join()
        detail = post('incidents/detail', admin_token=token, id=1)
        assert detail['frame'] == frame['frame_index']
        assert detail['display'] == display
        active = frame['result'].get('active_layout') or client.get('/api/waveform/profile').json()['layout']
        assert detail['layout'] == active
        assert detail['regions'] == frame['result']['bad_regions']
        assert detail['baseline_bad'] == frame['result']['baseline_bad']


def test_live_keyframe_retains_published_blocks_without_crossing_a_gap():
    from zhuru_wave_backend.services.scope_data import DisplayWindow
    from zhuru_wave_backend.services.video_source import VideoSourceSettings
    from test_live_acquisition import signal

    display = DisplayWindow()
    cap = SimpleNamespace(source=VideoSourceSettings(kind='hantek', capture_window_ms=250),
                          quality='', pipeline=SimpleNamespace(rate=10000, columns=(0, 1), ttl=None))
    for seq in range(4):
        cap.previous = SimpleNamespace(start=seq*400, samples=signal(seq).samples, received=seq*.1)
        display.ingest(cap)
        delta = display.live(cap, seq*.1)
        assert len(delta['batches']) == 1
    saved = display.keyframe(delta, {'level': 1})
    assert [b['stop'] for b in saved['batches']] == pytest.approx([.1, .2, .3])
    cap.quality = 'ACQUISITION_GAP'
    cap.previous = SimpleNamespace(start=2000, samples=signal(5).samples, received=.4)
    display.ingest(cap)
    fresh = display.keyframe(display.live(cap, .4), None)
    assert [b['stop'] for b in fresh['batches']] == [.4]
    assert len(saved['batches']) == 3


def test_replay_stops_at_seek_and_keeps_first_display(root):
    with TestClient(create_app()) as client:
        token, post, sid = play(client)
        store = client.app.state.incidents
        view = {'level': 3, 'bounds': [-3., 3., -.1, 2.5]}
        for _ in range(40):
            trigger = post('video/next', session_id=sid, batch_frames=4, scope_view=view)
            if trigger['result']['status'] == 'NG':
                break
        store.jobs.join()
        query = dict(admin_token=token, id=1)
        assert post('incidents/replay', **query) == {'pending': True}
        last = post('video/next', session_id=sid, scope_view={'level': 1})
        post('video/seek', session_id=sid, time_s=0, admin_token=token)
        store.jobs.join()
        clip = post('incidents/replay', **query)
        frames = clip['frames']
        assert frames[0]['time'] < 0 < frames[-1]['time'] < .1
        assert frames[-1]['frame'] == last['frame_index']
        assert frames[-1]['display']['capture']['view']['level'] == 1
        zero, = [f for f in frames if f['time'] == 0]
        assert zero['ng'] and zero['trigger']
        assert dict(zero['display'], batches=[clip['batches'][i] for i in zero['indices']]) == trigger['display']
        # 回放损坏不影响首帧或同步采样。
        bundle, = store.root.glob('*.replay.zst')
        bundle.write_bytes(b'bad')
        assert client.post('/api/incidents/replay', json=query).status_code == 404
        assert post('incidents/detail', **query)['display'] == trigger['display']
        assert post('incidents/view', **query)['display']


def test_replay_bounds_overlapping_events_and_deduplicates():
    from zhuru_wave_backend.services.incident_replay import ReplayBuffer, split_replay
    clips = {}

    def save(uid, anchor, frames):
        timeline, batches = split_replay(anchor, frames)
        clips[uid] = dict(timeline, batches=[b.data for b in batches])

    def submit(clips):
        for clip in clips:
            save(*clip)

    buffer = ReplayBuffer(SimpleNamespace(queue_replays=submit))
    batch = dict(paths=['A'*12])
    for i in range(270):
        trigger = {120:'a', 150:'b'}.get(i)
        result = dict(frame_index=i, status='NG' if trigger else 'OK', bad_regions=[])
        buffer.add(i/30, result, dict(batches=[batch]), None, trigger)
    for uid, first in [('a',30), ('b',60)]:
        frames = clips[uid]['frames']
        assert [f['frame'] for f in frames] == list(range(first, first+181))
        assert frames[0]['time'] == -3 and frames[-1]['time'] == 3
        assert frames[90]['time'] == 0 and frames[90]['ng']
        assert clips[uid]['batches'] == [batch]
    buffer.reset()
    assert not buffer.refs and not buffer.frames and buffer.points == 0


def test_short_recovery_reuses_event_and_excludes_ok_time(root):
    from zhuru_wave_backend.services.incident_capture import IncidentCapture
    from zhuru_wave_backend.services.wave_alarm import WaveAlarms
    from zhuru_wave_backend.services.waveform_detection import WaveformDetector, WaveSettings

    store = IncidentStore(root/'incidents')
    capture = IncidentCapture(store)
    alarms = WaveAlarms()
    detector = WaveformDetector(None, WaveSettings())
    try:
        for t, status in [(0, 'NG'), (1, 'NG'), (3, 'OK'), (13, 'NG'), (14, 'NG'),
                          (15, 'OK'), (25.1, 'NG'), (29, 'OK')]:
            result = dict(detector.empty_result(t), frame_index=int(30*t), status=status,
                          bad_regions=[7] if status == 'NG' else [])
            alarms.observe(result, None, False, lambda: None)
            capture.observe('demo', None, detector, result, False, incident_id=alarms.incident_id)
            assert bool(capture.replay_uid) == (t in (0, 25.1))
            store.jobs.join()
            if t == 13:
                event, = store.page(None, 5)['rows']
                assert event['outcome'] == 'active'
        assert alarms.latest == 5
        newer, older = store.page(None, 5)['rows']
        assert older['outcome'] == newer['outcome'] == 'recovered'
        assert older['duration'] == 5 and newer['duration'] == pytest.approx(3.9)
        assert store.reserved == 0 and not store.failed
    finally:
        store.shutdown()


def test_early_incident_uses_confirmed_interval_when_frame_ends_with_another_window():
    from zhuru_wave_backend.services.incident_capture import IncidentCapture

    saved = []
    store = SimpleNamespace(enabled=True, worker=True,
                            begin=lambda source, detector, result, *args: saved.append(result) or 'first')
    capture = IncidentCapture(store)
    short = dict(early=True, status='NG', hit=True, first_sample=400, end_sample=900)
    whole = dict(status='UNKNOWN', hit=None, first_sample=0, end_sample=1000)
    raw = dict(whole, mode='decide', windows=[short, whole])
    result = dict(time_s=1., status='UNKNOWN', raw_check=raw)
    capture.observe('csv', None, None, result, False, incident_id=1)
    event, = saved
    assert event['status'] == 'NG' and capture.replay_uid == 'first'
    assert event['raw_check']['first_sample'] == 400 and event['raw_check']['end_sample'] == 900
    assert result['status'] == 'UNKNOWN' and result['raw_check']['end_sample'] == 1000
