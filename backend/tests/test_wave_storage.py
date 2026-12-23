"""切换数据盘只影响新任务，已有索引和读权限保持不变。"""
from threading import Event

from fastapi.testclient import TestClient
import pytest

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.acquisition import Acquisition
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.wave_storage import WaveStorage
from test_incidents import play, run_file
from test_live_acquisition import signal
from test_monitor_phase_one import post, setup, SUP


def test_change_while_recording_preserves_history_and_exports(tmp_path, monkeypatch):
    base, disk = tmp_path/'app', tmp_path/'数据 盘'
    disk.mkdir()
    monkeypatch.setenv('APP_DATA_DIR', str(base))
    monkeypatch.setenv('ZEBO_DISABLE_NATIVE', '1')
    with TestClient(create_app()) as client:
        token = setup(client)
        reader = Acquisition(VideoSourceSettings(kind='live_demo'))
        recorder = client.app.state.recorder
        recorder.attach(reader)
        save = 'recordings/storage/save'
        a = recorder.start(reader, False)['id']
        result = post(client, save, admin_token=token, directory=str(disk))
        assert result['directory'] == str(disk.resolve()) and result['custom']
        recorder.offer(reader, signal(0))
        recorder.stop(a)
        recorder.worker.join(5)
        assert recorder.status()['state'] == 'complete'
        b = recorder.start(reader, False)['id']
        recorder.offer(reader, signal(1))
        recorder.stop(b)
        recorder.worker.join(5)
        assert (base/'recordings'/a/'metadata.json').is_file()
        assert (disk/'recordings'/b/'metadata.json').is_file()
        assert not (disk/'recordings'/a).exists() and not (base/'recordings'/b).exists()
        assert not (disk/'users').exists() and (base/'users'/'admin.json').is_file()
        assert {i['id'] for i in post(client,'recordings/list',admin_token=token)} == {a,b}
        opened = post(client,'recordings/open',admin_token=token,id=a)
        output = post(client,'recordings/export',admin_token=token,handle=opened['handle'],start=0,count=300)
        assert (disk/'recordings'/'exports'/output['name']).is_file()
        response = client.post('/api/'+save, json={'admin_token':token, 'directory':'relative/path'})
        assert response.status_code == 422
        assert WaveStorage(base).current == disk.resolve()
        post(client, 'users/logout', admin_token=token)
        key = post(client, 'users/login', username='supervisor', password=SUP)['admin_token']
        for route in ['recordings/storage', save]:
            assert client.post('/api/'+route, json={'admin_token':key,'directory':None}).status_code == 403
        assert WaveStorage(base).current == disk.resolve()


def test_incident_destination_fixed_before_queue_and_survives_restart(tmp_path, monkeypatch):
    base, disk = tmp_path/'app', tmp_path/'custom'
    disk.mkdir()
    monkeypatch.setenv('APP_DATA_DIR', str(base))
    monkeypatch.delenv('ZV_INCIDENT_ARCHIVE', raising=False)
    with TestClient(create_app()) as client:
        token, send, sid = play(client)
        send('recordings/storage/save', admin_token=token, directory=str(disk))
        store = client.app.state.incidents
        release = Event()
        assert store._submit(release.wait, 8)
        try:
            for _ in range(26):
                if send('video/next', session_id=sid, batch_frames=6)['ended']:
                    break
            send('recordings/storage/save', admin_token=token, directory=None)
        finally:
            release.set()
        store.jobs.join()
        assert len(list((disk/'incidents').glob('*.tar.zst'))) == 1
        assert not (disk/'incidents'/'index.sqlite3').exists()
        assert not list((base/'incidents').glob('*.tar.zst'))
        run_file(client, send, send('waveform/open', detecting=True)['session_id'])
        assert len(list((base/'incidents').glob('*.tar.zst'))) == 1
    with TestClient(create_app()) as client:
        token = post(client,'users/login',username='admin',password='phase-two-test')['admin_token']
        def read(number):
            return post(client,'incidents/detail',admin_token=token,id=number)
        assert read(1)['display'] and read(2)['display']
        for number in (1, 2):
            assert post(client,'incidents/replay',admin_token=token,id=number)['frames']
        unplugged = disk.rename(tmp_path/'offline')
        assert read(1)['evidence'] == 'partial' and read(2)['display']
        unplugged.rename(disk)
        assert read(1)['evidence'] == 'complete' and read(1)['display']
        assert not post(client,'recordings/storage',admin_token=token)['custom']


def test_invalid_destination_keeps_last_setting(tmp_path):
    config = WaveStorage(tmp_path/'app')
    bad = tmp_path/'bad'
    bad.mkdir()
    (bad/'incidents').write_text('do not replace')
    with pytest.raises((ValueError,OSError)):
        config.select(bad)
    assert (bad/'incidents').read_text() == 'do not replace'
    assert config.current == config.default and not config.file.exists()
