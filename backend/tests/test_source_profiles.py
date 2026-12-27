"""三种来源分别保存，保留旧配置和旧客户端的缓存释放语义。"""
import json

import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.raw_signal_detection import write_csv
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.video_source import VideoSourceSettings, VideoSourceStore


def test_legacy_fields_belong_to_one_source(tmp_path):
    path = tmp_path / 'source.json'
    old = VideoSourceSettings(kind='csv', scan_channel='X2', beam_channel='X1', ttlb_channel='Y1',
                              scan_min=-1.89, beam_max=.39, device_ranges=(1, 2, 3, 4), device_rate=500000,
                              capture_window_ms=320, import_window_ms=80, demo_seed=114)
    path.write_text(old.model_dump_json(), encoding='utf-8')
    store = VideoSourceStore(path)
    assert store.current() == old
    profiles = store.editor()['profiles']
    assert profiles['csv'] == old.model_dump()
    assert profiles['hantek'] == VideoSourceSettings(kind='hantek', device_ranges=(1, 2, 3, 4),
                                                     device_rate=500000, capture_window_ms=320).model_dump()
    assert profiles['demo'] == VideoSourceSettings(kind='demo', demo_seed=114).model_dump()


def test_profiles_follow_switch_and_restart_without_overwriting_import(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    path = '/api/video/source/'
    with TestClient(create_app()) as client:
        token = client.post('/api/users/setup', json={'password': 'SourceProfiles123'}).json()['admin_token']

        def save(source, **extra):
            response = client.post(path+'save', json={'admin_token': token, 'source': source,
                                                      'keep_import': True, **extra})
            assert response.is_success, response.text
            return response.json()['source']

        def editor():
            return client.post(path+'config', json={'admin_token': token, 'include_profiles': True}).json()

        assert client.post(path+'config', json={'admin_token': 'bad', 'include_profiles': True}).status_code == 403
        assert editor()['active'] == 'csv'
        device = save(dict(kind='hantek', scan_min=-4, scan_max=4, beam_max=3, ttlb_channel='X2',
                           device_ranges=[7, 8, 9, 10], capture_window_ms=350, auto_expand=False,
                           device_block_size=4096))
        assert device['device_block_size'] == 4096
        csv = write_csv(generate(duration=1))
        imported = save(dict(kind='csv', scan_channel='X2', beam_channel='X1', ttlb_channel='Y1',
                             scan_min=-2, scan_max=2, beam_max=.9, raw_window_s=.08,
                             import_window_ms=90), csv_text=csv)
        cache = tmp_path / 'video' / 'raw' / (imported['raw_id'] + '.npz')
        demo = save(dict(kind='live_demo', demo_seed=9, demo_duration=8, demo_case='intermittent',
                         scan_min=-5, beam_max=4, raw_window_s=.12))
        assert cache.exists() and not demo['raw_id']
        assert editor() == {'active': 'demo', 'profiles': {'demo': demo, 'hantek': device, 'csv': imported}}
        assert 'profiles' not in client.get(path.rstrip('/')).json()
        assert client.post(path+'config', json={'admin_token': token}).json() == demo

    store = VideoSourceStore()
    assert store.editor()['active'] == 'demo'
    assert store.current() == VideoSourceSettings(**demo)
    restored = store.editor()['profiles']
    assert store.save(VideoSourceSettings(**restored['hantek']), keep_import=True) == VideoSourceSettings(**device)
    store = VideoSourceStore()
    with pytest.raises(ValueError, match='更改通道'):
        store.save(VideoSourceSettings(**dict(imported, scan_channel='Y2')))
    assert store.save(VideoSourceSettings(**store.editor()['profiles']['csv'])) == VideoSourceSettings(**imported)
    assert cache.exists()
    store.save(VideoSourceSettings(**device), keep_import=True)
    store.save(VideoSourceSettings(**imported), csv_text=csv)
    assert not cache.exists()
    assert len(list(cache.parent.glob('*.npz'))) == 1


def test_profile_write_failure_is_atomic(tmp_path, monkeypatch):
    path = tmp_path / 'source.json'
    store = VideoSourceStore(path)
    store.save(VideoSourceSettings(kind='hantek', scan_max=8))
    saved = store.editor()

    def fail(*_):
        raise OSError('disk full')

    monkeypatch.setattr('os.replace', fail)
    with pytest.raises(OSError, match='disk full'):
        store.save(VideoSourceSettings(kind='demo', scan_max=9))
    assert store.editor() == saved == VideoSourceStore(path).editor()
    assert not list(tmp_path.glob('*.tmp'))


def test_old_hardware_profile_gets_8192_without_changing_saved_settings(tmp_path):
    path = tmp_path / 'source.json'
    path.write_text(json.dumps({'kind':'csv', 'profiles':{'hantek':{
        'kind':'hantek', 'device_rate':500000, 'capture_window_ms':320,
        'scan_channel':'X2', 'beam_channel':'X1', 'ttlb_channel':'Y1'}}}), encoding='utf-8')
    config = VideoSourceStore(path).editor()['profiles']['hantek']
    assert (config['device_block_size'], config['device_rate']) == (8192, 500000)
    assert (config['scan_channel'], config['capture_window_ms']) == ('X2', 320)
    assert VideoSourceSettings(kind='hantek').device_rate == 1250000


@pytest.mark.parametrize('value', [0, 4097, 8192.0, 16384, True, '8192', None])
def test_hardware_profile_rejects_unsupported_trigger_length(value):
    with pytest.raises(ValueError):
        VideoSourceSettings(kind='hantek', device_block_size=value)
