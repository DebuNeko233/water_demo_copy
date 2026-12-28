"""原生录制格式、原接口导入、持久化和有界回放。"""
from dataclasses import asdict

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.collector_recording import CollectorRecording, HEADER
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.waveform_detection import WaveLayout


def recording(path, mask=15, rate=20000., frames=40000, **changes):
    fields = dict(magic=b'ZWRAW01\0', version=1, mask=mask, channels=mask.bit_count(),
                  kind=1, rate=rate, start=500000, frames=frames, unix=0, reserved=bytes(8))
    fields.update(changes)
    values = np.tile(np.array([-.5, .5, 1., 2.], dtype='<f4')[:mask.bit_count()], (frames, 1))
    path.write_bytes(HEADER.pack(*fields.values()) + values.tobytes())
    return values


def test_physical_channel_mapping_and_native_volts(tmp_path):
    path = tmp_path / 'record.zwraw'
    values = recording(path, mask=10)  # 非连续的CH2、CH4，文件仅两列。
    rec = CollectorRecording(path, 'Y2', 'Y1')
    try:
        assert rec.columns == [1, 0] and rec.rate == 20000
        assert rec.start_index == 500000 and rec.frames == 40000
        assert isinstance(rec.values, np.memmap)
        np.testing.assert_array_equal(rec.values, values)
        rec.validate_values()
    finally:
        rec.close()
    assert rec.values is None


@pytest.mark.parametrize('changes', [
    {'magic': b'NOTRAW01'}, {'version': 2}, {'kind': 2}, {'mask': 16},
    {'channels': 3}, {'frames': 0}, {'rate': 0}, {'rate': float('nan')},
    {'rate': float('inf')}, {'rate': 1e-20},
])
def test_rejects_broken_header(tmp_path, changes):
    path = tmp_path / 'record.zwraw'
    recording(path, **changes)
    with pytest.raises(ValueError):
        CollectorRecording(path)


def test_truncation_mapping_and_nonfinite_values(tmp_path):
    path = tmp_path / 'record.zwraw'
    recording(path, mask=3)
    for channels in [('X1', 'X1'), ('X1', 'Y2')]:
        with pytest.raises(ValueError): CollectorRecording(path, *channels)
    with path.open('r+b') as f: f.truncate(path.stat().st_size - 1)
    with pytest.raises(ValueError): CollectorRecording(path)
    recording(path)
    with path.open('r+b') as f:
        f.seek(HEADER.size)
        f.write(np.array([float('nan')], dtype='<f4').tobytes())
    rec = CollectorRecording(path)
    try:
        with pytest.raises(ValueError): rec.validate_values()
    finally: rec.close()


def test_import_replay_restart_reject_and_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path / 'app'))
    path = tmp_path / 'record.zwraw'
    recording(path)
    with TestClient(create_app()) as client:
        token = client.post('/api/users/setup', json={'password': 'CollectorRaw123'}).json()['admin_token']
        req = {'source': {'kind': 'csv'}, 'csv_path': str(path), 'admin_token': token}
        assert client.post('/api/video/source/save', json={**req, 'admin_token': 'bad'}).status_code == 403
        saved = client.post('/api/video/source/save', json=req)
        assert saved.status_code == 200, saved.text
        source = saved.json()['source']
        assert source['raw_collector']
        profile = {'layout': asdict(WaveLayout(640, 480, 320, 72, 192, 360, 256, 220, 140))}
        assert client.post('/api/waveform/profile/save', json={'admin_token': token, 'profile': profile}).status_code == 200
        frame = client.post('/api/waveform/open', json={'detecting': True}).json()
        assert frame['duration_s'] == 2 and frame['frame']['display']['batches']
        result = frame['frame']['result']
        assert result['continuity_unverified'] and result['status'] == 'UNKNOWN'
        assert result['raw_check']['quality'] == 'missing_index'
        assert client.post('/api/video/source/save', json={**req, 'csv_path': str(tmp_path / 'absent.zwraw')}).status_code == 422
        assert client.post('/api/video/source/config', json={'admin_token': token}).json() == source
        assert client.post('/api/video/source/save', json={**req, 'source': {**source, 'scan_channel': 'X2'}, 'csv_path': None}).status_code == 422
        cache = tmp_path / 'app/video/raw'
        assert len(list(cache.glob('*.zwraw'))) == 1
    path.unlink()  # 回放使用持久副本，不依赖原录制位置。
    with TestClient(create_app()) as client:
        cap = RawWaveCapture(VideoSourceSettings(**source))
        assert cap.duration_s == 2 and not hasattr(cap, 'data')
        assert cap.seek(30)
        a = cap.read()[1]
        cap.seek(30)
        np.testing.assert_array_equal(a, cap.read()[1])
        assert np.count_nonzero(a[:, :, 1]) > 0
        cap.release()
        assert cap.recording.values is None and cap.read() == (False, None)
        token = client.post('/api/users/login', json={'username':'admin', 'password': 'CollectorRaw123'}).json()['admin_token']
        assert client.post('/api/video/source/save', json={'admin_token': token, 'source': {'kind': 'demo'}}).status_code == 200
        assert not list(cache.glob('*'))


def test_long_recording_is_mapped_not_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path / 'app'))
    path = tmp_path / 'long.zwraw'
    # 超过旧600万点限制：稀疏文件，数据恒0，不为测试占用大量磁盘。
    frames = 10_000_000
    with path.open('wb') as f:
        f.write(HEADER.pack(b'ZWRAW01\0', 1, 3, 2, 1, 1_000_000., 0, frames, 0, bytes(8)))
        f.truncate(HEADER.size + frames * 8)
    from zhuru_wave_backend.services.video_source import VideoSourceStore
    source = VideoSourceStore().save(VideoSourceSettings(
        kind='csv', recording_start_s=9, recording_duration_s=.5), csv_path=str(path))
    cap = RawWaveCapture(source)
    try:
        assert cap.duration_s == .5 and cap.recording_lo == 9_000_000
        assert cap.recording.values.shape == (frames, 2)
        cap.seek(12)
        assert cap.read()[0]
    finally: cap.release()


def test_failed_copy_or_config_keeps_previous_cache(tmp_path, monkeypatch):
    from zhuru_wave_backend.services.video_source import VideoSourceStore
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path / 'app'))
    path = tmp_path / 'record.zwraw'
    recording(path)
    store = VideoSourceStore()
    source = store.save(VideoSourceSettings(kind='csv'), csv_path=str(path))
    cache = tmp_path / 'app/video/raw'
    before = set(cache.iterdir())
    with path.open('r+b') as f:
        f.seek(HEADER.size)
        f.write(np.array([float('inf')], dtype='<f4').tobytes())
    with pytest.raises(ValueError): store.save(source, csv_path=str(path))
    assert set(cache.iterdir()) == before and store.current() == source
    recording(path)
    def fail_replace(*args): raise OSError('disk error')
    monkeypatch.setattr('zhuru_wave_backend.services.video_source.os.replace', fail_replace)
    with pytest.raises(OSError): store.save(source, csv_path=str(path))
    assert set(cache.iterdir()) == before and store.current() == source


def test_size_bound_and_short_header(tmp_path, monkeypatch):
    path = tmp_path / 'record.zwraw'
    path.write_bytes(bytes(63))
    with pytest.raises(ValueError): CollectorRecording(path)
    recording(path)
    monkeypatch.setattr('zhuru_wave_backend.services.collector_recording.MAX_RECORDING_BYTES', 100)
    with pytest.raises(ValueError): CollectorRecording(path)


def test_selected_range_frame_rounding_and_clamping(tmp_path):
    path = tmp_path / 'range.zwraw'
    recording(path)
    rec = CollectorRecording(path)
    try:
        assert rec.frame_range() == (0, 40000)
        assert rec.frame_range(1, .25) == (20000, 25000)
        assert rec.frame_range(1.5, 0) == (30000, 40000)
        assert rec.frame_range(1.5, 10) == (30000, 40000)
        assert rec.frame_range(.000025, .005) == (1, 101)
        for start, duration in [(2, 0), (3, 1), (0, .00001), (-1, 1), (0, -1),
                                (float('nan'), 1), (0, float('inf'))]:
            with pytest.raises(ValueError): rec.frame_range(start, duration)
    finally: rec.close()


def test_selected_range_replay_does_not_include_surrounding_samples(tmp_path, monkeypatch):
    from zhuru_wave_backend.services.video_source import VideoSourceStore
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path / 'app'))
    path = tmp_path / 'range.zwraw'
    recording(path, mask=3)
    values = np.memmap(path, dtype='<f4', mode='r+', offset=HEADER.size, shape=(40000, 2))
    values[:20000] = [-.5, .5]
    values[20000:25000] = [1., 2.]
    values[25000:] = [-1., 1.]
    values.flush()
    values._mmap.close()
    store = VideoSourceStore()
    source = store.save(VideoSourceSettings(kind='csv', recording_start_s=1,
                                           recording_duration_s=.25), csv_path=str(path))
    cap = RawWaveCapture(source)
    try:
        assert (cap.recording_lo, cap.recording_hi) == (20000, 25000)
        assert cap.duration_s == .25 and cap.frame_count == 8
        first = cap.read()[1]
        # 范围外两段是不同坐标；所选短片段只能包含一个3×3绿色点。
        assert np.count_nonzero(first[:, :, 1]) == 9
        cap.seek(7)
        np.testing.assert_array_equal(first, cap.read()[1])
        assert cap.read() == (False, None)
    finally: cap.release()


def test_change_range_without_reimport_and_invalid_save_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path / 'app'))
    path = tmp_path / 'range.zwraw'
    recording(path)
    with TestClient(create_app()) as client:
        token = client.post('/api/users/setup', json={'password': 'CollectorRaw123'}).json()['admin_token']
        req = {'admin_token': token, 'source': {'kind': 'csv'}, 'csv_path': str(path)}
        saved = client.post('/api/video/source/save', json=req).json()['source']
        cache = tmp_path / 'app/video/raw' / (saved['raw_id'] + '.zwraw')
        before = cache.stat()
        req = {'admin_token': token, 'source': {**saved, 'recording_start_s': 1,
                                               'recording_duration_s': .5}}
        response = client.post('/api/video/source/save', json=req)
        assert response.status_code == 200, response.text
        selected = response.json()['source']
        assert not response.json()['reference_invalidated']
        assert selected['raw_id'] == saved['raw_id']
        assert cache.stat().st_mtime_ns == before.st_mtime_ns
        snap = client.post('/api/video/snapshot', json={'admin_token': token}).json()
        assert snap['duration_s'] == .5 and snap['time_s'] == 0 and snap['display']['batches']
        req['source']['recording_start_s'] = 2
        assert client.post('/api/video/source/save', json=req).status_code == 422
        assert client.post('/api/video/source/config', json={'admin_token': token}).json() == selected
        # 新文件的错误范围也不遗留导入副本。
        req['csv_path'] = str(path)
        assert client.post('/api/video/source/save', json=req).status_code == 422
        assert len(list(cache.parent.glob('*.zwraw'))) == 1
    with TestClient(create_app()) as client:
        profile = {'layout': asdict(WaveLayout(640, 480, 320, 72, 192, 360, 256, 220, 140))}
        token = client.post('/api/users/login', json={'username':'admin', 'password': 'CollectorRaw123'}).json()['admin_token']
        client.post('/api/waveform/profile/save', json={'admin_token': token, 'profile': profile})
        opened = client.post('/api/waveform/open', json={'admin_token': token}).json()
        assert opened['duration_s'] == .5
        packet = client.post('/api/video/seek', json={'admin_token':token,'session_id': opened['session_id'], 'time_s': .2}).json()
        assert packet['time_s'] == .2 and packet['display']['batches']


def test_single_frame_selection_still_runs_detection_after_preview(tmp_path):
    path = tmp_path / 'record.zwraw'
    recording(path)
    with TestClient(create_app()) as client:
        token = client.post('/api/users/setup', json={'password': 'CollectorRaw123'}).json()['admin_token']
        source = dict(kind='csv', recording_start_s=.4, recording_duration_s=.02)
        req = dict(admin_token=token, source=source, csv_path=str(path))
        assert client.post('/api/video/source/save', json=req).is_success
        session = client.post('/api/waveform/open', json={'admin_token': token}).json()
        assert session['frame_count'] == 1 and session['frame']['display']['begin'] == 8000
        sid = {'session_id': session['session_id']}
        assert client.post('/api/video/detection/start', json=sid).is_success
        frame = client.post('/api/video/next', json=sid).json()
        assert frame['frame_index'] == 0 and frame['detecting']
        assert frame['result']['signal']['start_index'] == 508000
        assert frame['result']['signal']['samples'] == 400
        assert client.post('/api/video/next', json=sid).json()['ended']


def test_import_window_respects_recording_selection(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path / 'app'))
    path = tmp_path / 'record.zwraw'
    recording(path)
    with TestClient(create_app()) as client:
        token = client.post('/api/users/setup', json={'password': 'CollectorRaw123'}).json()['admin_token']
        source = dict(kind='csv', recording_start_s=.4, recording_duration_s=.6, raw_window_s=.04)
        req = dict(admin_token=token, source=source, csv_path=str(path))
        saved = client.post('/api/video/source/save', json=req).json()['source']
        assert saved['import_window_ms'] == 250
        profile = {'layout': asdict(WaveLayout(640, 480, 320, 72, 192, 360, 256, 220, 140))}
        assert client.post('/api/waveform/profile/save', json={'admin_token': token, 'profile': profile}).status_code == 200
        for ms, stop in [(250, 13000), (75, 9500), (2000, 20000)]:
            req = dict(admin_token=token, source={**saved, 'import_window_ms': ms})
            updated = client.post('/api/video/source/save', json=req).json()
            assert not updated['reference_invalidated'] and updated['source']['raw_id'] == saved['raw_id']
            session = client.post('/api/waveform/open', json={'admin_token': token, 'detecting': False}).json()
            display = session['frame']['display']
            assert (display['begin'], display['end']) == (8000, stop)
            seek = dict(admin_token=token, session_id=session['session_id'], time_s=.59)
            end = client.post('/api/video/seek', json=seek).json()['display']
            assert (end['begin'], end['end']) == (max(8000, 20000-ms*20), 20000)
