"""独立录制、预缓存、权限、精确回放及写盘故障回归。"""

import base64
import errno
import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services import recording_writer as writer
from zhuru_wave_backend.services.acquisition import Acquisition, Chunk
from zhuru_wave_backend.services.playback import PlaybackLibrary
from zhuru_wave_backend.services.recording_hub import RecordingHub
from zhuru_wave_backend.services.recording_metadata import inspect_recording
from zhuru_wave_backend.services.scope_render import render
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from test_live_acquisition import configure


def chunk(i, n=300, rate=20000, cols=2):
    a = np.random.default_rng(13 + i).normal(size=(n, cols)).astype('<f4')
    a.flags.writeable = False
    return Chunk(i, n * i, rate, a, 1760000000000 + i, time.monotonic())


def fixture(root, *, hardware=False, parts=6):
    key = 'f' * 32
    s = VideoSourceSettings(
        kind='hantek' if hardware else 'live_demo',
        scan_channel='X2',
        beam_channel='X1',
        ttlb_channel='Y1',
    )
    blocks = [chunk(i, cols=3 if hardware else 2) for i in range(parts)]
    with writer.ArchiveWriter(
        root / key, s, 7 if hardware else 3, segment_bytes=4000
    ) as out:
        for b in blocks:
            out.append(b, 0)
        out.commit('', 0)
    return key, blocks


def finished(hub):
    with hub.cv:
        assert hub.cv.wait_for(
            lambda: hub.status()['state'] not in ('recording', 'stopping'), 5
        )
    return hub.status()


@pytest.mark.parametrize(
    'timestamps, expected',
    [([0, 8, 16], 40.96), ([0], None), ([0, 0], None), ([0, 10, 8], None)],
)
def test_recorded_time_uses_complete_host_intervals(tmp_path, timestamps, expected):
    source = VideoSourceSettings(kind='hantek', scan_channel='X2', beam_channel='X1')
    root = tmp_path / 'recorded'
    with writer.ArchiveWriter(root, source, 3) as archive:
        for i, ms in enumerate(timestamps):
            rows = 4096 if i else 2048
            block = chunk(i, n=rows, rate=1250000)
            archive.append(replace(block, start=archive.frames, host_ms=1760000000000 + ms), 0)
        archive.commit('', 1)
    data = json.loads((root / 'metadata.json').read_text())
    assert data['continuity'] == 'UNVERIFIED'
    assert data['actual_block_size'] == (2048 if len(timestamps) == 1 else None)
    if expected is None:
        assert 'recorded_time_pct' not in data and 'host_span_ms' not in data
    else:
        assert data['host_span_ms'] == 16
        assert data['recorded_time_pct'] == pytest.approx(expected)


@pytest.mark.parametrize('n,cols,capacity', [
    (4096, 2, 2048), (4096, 3, 2048), (8192, 2, 1536), (8192, 3, 1024),
])
def test_hardware_preview_recording_and_playback_preserve_trigger_length(tmp_path, n, cols, capacity):
    source = VideoSourceSettings(
        kind='hantek', device_block_size=n, scan_channel='X2', beam_channel='X1',
        ttlb_channel='Y1' if cols == 3 else '',
    )
    hub = RecordingHub(tmp_path)
    reader = Acquisition(source)
    hub.attach(reader)
    assert hub.status()['capacity'] == capacity
    blocks = []
    for i in range(3):
        b = chunk(i, n=n, rate=1250000, cols=cols)
        samples = b.samples.copy()
        if cols == 3:
            samples[:, 1] = 0  # 全部点通过 TTLB，直接检查原始触发边界。
        samples.flags.writeable = False
        blocks.append(replace(b, samples=samples, host_ms=b.host_ms+15*i))
    reader.publish(blocks[0])
    key = hub.start(reader, True)['id']
    for b in blocks[1:]:
        reader.publish(b)
    preview = hub.latest(reader, 0)
    assert preview['frames'] == n
    assert preview['values'].shape == (n, cols)
    assert preview['values'].tobytes() == blocks[-1].samples.tobytes()
    hub.stop(key)
    state = finished(hub)
    assert state['state'] == 'complete' and state['pre_blocks'] == 1
    assert state['frames'] == 3*n and state['blocks'] == 3
    metadata = json.loads((tmp_path / key / 'metadata.json').read_text())
    assert metadata['requested_block_size'] == metadata['actual_block_size'] == n
    assert metadata['recorded_time_pct'] == pytest.approx(100_000 * 2*n / 1250000 / 32)
    lib = PlaybackLibrary(tmp_path)
    ref = lib.open(key, None)
    full = lib.read(ref['handle'], 0, 3*n, xy=True)
    assert full[0].tobytes() == b''.join(b.samples.tobytes() for b in blocks)
    assert full[3].tolist() == [[b.start, n, b.host_ms] for b in blocks]
    req = SimpleNamespace(mode='crt', x='X2', y='X1', ttl=source.ttlb_channel, start=0)
    batch = render(full, req)['display']['batches'][0]
    steps = np.frombuffer(base64.b64decode(batch['steps'][0]), dtype='<u2')
    # 8192 点可拆成两个写盘包，但不能在 4096 的位置切断显示和触发。
    assert len(steps) == 3*n
    assert np.flatnonzero(steps == 0).tolist() == [0, n, 2*n]


def test_archive_rejects_oversize_trigger(tmp_path):
    source = VideoSourceSettings(kind='hantek')
    with writer.ArchiveWriter(tmp_path / 'oversize', source, 3) as archive:
        with pytest.raises(ValueError, match='Invalid recording buffer'):
            archive.append(chunk(0, n=8193), 0)


@pytest.mark.parametrize('hardware', [True, False])
def test_every_byte_and_index_survives_segment_boundary(tmp_path, hardware):
    key, blocks = fixture(tmp_path, hardware=hardware)
    manifest = tmp_path / key / 'metadata.json'
    _, meta = inspect_recording(str(manifest), '*')
    assert len(meta['parts']) == len(blocks)
    library = PlaybackLibrary(tmp_path)
    rec = library.open(key, None)
    assert rec['x'] == ('X2' if hardware else 'X1') and rec['ttl'] == (
        'Y1' if hardware else ''
    )
    handle = rec['handle']
    source = np.concatenate([b.samples for b in blocks])
    result = library.read(handle, 0, len(source))
    assert result[0].tobytes() == source.tobytes()
    assert result[5] == []  # 触发索引保留，显示连续。
    origin = np.fromfile(
        manifest.parent / 'source_index.bin', dtype='<u8', offset=8
    ).reshape(-1, 3)
    for i, b in enumerate(blocks):
        assert origin[i].tolist() == [i, b.start, 0]
        assert result[3][i].tolist() == [b.start, len(b.samples), b.host_ms]
    assert np.array_equal(library.read(handle, 297, 500)[0], source[297:797])
    assert np.array_equal(library.read(handle, 1799, 200)[0], source[-1:])
    with pytest.raises(ValueError):
        library.read(handle, 1800, 1)
    with pytest.raises(ValueError):
        library.export(handle, 1799, 2)
    csv = library.export(handle, 298, 405)
    exported = np.loadtxt(tmp_path / 'exports' / csv['name'], delimiter=',', skiprows=1)
    np.testing.assert_array_equal(exported[:, 4:].astype('f4'), source[298:703])
    assert list(exported[[0, 2, 302], 2]) == [0, 300, 600]
    assert list(exported[:, 0]) == list(range(298, 703))
    assert library.open(None, str(manifest))['frames'] == 1800
    with (manifest.parent / 'part_0002.zwraw').open('ab') as f:
        f.write(b'x')
    with pytest.raises(ValueError):
        library.read(handle, 300, 20)


@pytest.mark.parametrize('mode', ['split', 'overlay', 'xy', 'crt'])
def test_scope_modes_and_deterministic_last_sample(tmp_path, mode):
    key, _ = fixture(tmp_path, hardware=True)
    lib = PlaybackLibrary(tmp_path)
    rec = lib.open(key, None)
    req = SimpleNamespace(
        mode=mode, channels=['X1', 'X2', 'Y1'], x='X2', y='X1', ttl='Y1', start=0
    )
    for start in (0, 1799):
        req.start = start
        window = lib.read(rec['handle'], start, 1000)
        view = render(window, req)
        assert 'png' not in view
        disp = view['display']
        assert disp['mode'] == mode
        assert view['count'] == min(1800 - start, 1000)
        assert disp == render(window, req)['display']
        if mode in ('split', 'overlay'):
            actual = np.frombuffer(base64.b64decode(disp['values']), '<f4').reshape(-1,3)
            np.testing.assert_array_equal(actual, window[0][:,[0,2,1]])
    if mode in ('xy', 'crt'):
        req.ttl = req.x
        with pytest.raises(ValueError):
            render(window, req)


def test_recording_input_independent_of_detector_buffer_and_precache(tmp_path):
    reader = Acquisition(VideoSourceSettings(kind='live_demo'), capacity=1)
    hub = RecordingHub(tmp_path)
    hub.attach(reader)
    for i in range(80):
        reader.publish(chunk(i))
    saved = hub.start(reader, True)
    assert saved['pre_blocks'] == 64
    with pytest.raises(ValueError):
        hub.start(reader, False)
    for i in range(80, 120):
        reader.publish(chunk(i))
    assert reader.dropped == 119
    with pytest.raises(ValueError):
        hub.stop('stale')
    hub.stop(saved['id'])
    state = finished(hub)
    assert (
        state['state'] == 'complete' and state['blocks'] == 104 and state['gaps'] == 0
    )
    lib = PlaybackLibrary(tmp_path)
    rec = lib.open(state['id'], None)
    rows = lib.read(rec['handle'], 0, state['frames'])[0]
    assert rows.tobytes() == b''.join(
        chunk(i).samples.tobytes() for i in range(16, 120)
    )
    hub.start(reader, False)
    reader.publish(chunk(120))
    reader.restarts += 1
    reader.publish(chunk(0))
    reader.close()
    status = finished(hub)
    assert (
        status['state'] == 'partial'
        and status['reason'] == 'source_closed'
        and status['gaps'] == 1
    )
    manifest = json.loads((tmp_path / status['id'] / 'metadata.json').read_text())
    assert manifest['break_offsets'] == [300] and manifest['total_frames'] == 600
    lib = PlaybackLibrary(tmp_path)
    handle = lib.open(status['id'], None)['handle']
    assert lib.read(handle, 100, 300)[5] == [200]


def test_slow_disk_cannot_block_detection_or_silently_overwrite(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    original = writer.ArchiveWriter.append

    def slow(self, *args):
        entered.set()
        assert release.wait(5)
        original(self, *args)

    monkeypatch.setattr(writer.ArchiveWriter, 'append', slow)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    hub = RecordingHub(tmp_path, capacity=2)
    hub.attach(reader)
    hub.start(reader, False)
    reader.publish(chunk(0))
    try:
        assert entered.wait(3)
        for i in range(1, 6):
            reader.publish(chunk(i))
        assert hub.status()['reason'] == 'queue_full'
        assert [reader.take(0)[0].sequence for _ in range(6)] == list(range(6))
    finally:
        release.set()
    s = finished(hub)
    assert s['blocks'] == 3 and s['state'] == 'partial'
    lib = PlaybackLibrary(tmp_path)
    assert lib.open(s['id'], None)['complete'] is False


@pytest.mark.parametrize(
    'code,reason', [(errno.ENOSPC, 'disk_full'), (errno.EIO, 'write_failed')]
)
def test_disk_fault_keeps_detector_and_no_manifest(tmp_path, monkeypatch, code, reason):
    def broken(*_):
        raise OSError(code, 'injected')

    monkeypatch.setattr(writer, 'check_space', broken)
    hub = RecordingHub(tmp_path)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    hub.attach(reader)
    hub.start(reader, False)
    reader.publish(chunk(0))
    state = finished(hub)
    assert state['state'] == 'error' and state['reason'] == reason
    assert not (tmp_path / state['id'] / 'metadata.json').exists()
    assert reader.take(0)[0].sequence == 0
    assert not PlaybackLibrary(tmp_path).catalog('')[0]['readable']


def test_stop_without_data_or_rate_change(tmp_path):
    hub = RecordingHub(tmp_path)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    hub.attach(reader)
    hub.stop(hub.start(reader, False)['id'])
    assert finished(hub)['reason'] == 'empty'
    hub.start(reader, False)
    reader.publish(chunk(0))
    reader.publish(chunk(1, rate=10000))
    state = finished(hub)
    assert (
        state['state'] == 'partial'
        and state['reason'] == 'rate_changed'
        and state['blocks'] == 1
    )


def test_no_path_escape_or_unpublished_playback(tmp_path):
    root = tmp_path / 'recordings'
    lib = PlaybackLibrary(root)
    key, _ = fixture(root)
    with pytest.raises(ValueError):
        lib.open('../' + key, None)
    with pytest.raises(ValueError):
        lib.open(None, 'relative/metadata.json')
    with pytest.raises(ValueError):
        lib.read('unknown', 0, 10)
    part = root / key / 'part_0001.zwraw'
    original = part.with_suffix('.backup')
    part.rename(original)
    try:
        part.symlink_to(original)
    except OSError:
        pytest.skip('Symlinks unavailable')
    with pytest.raises(ValueError):
        lib.open(key, None)


def test_permissions_live_playback_and_logout(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        dev, post = configure(c)

        def call(route, **kw):
            return post('recordings/' + route, admin_token=dev, **kw)

        post('users/accounts/create', username='supervisor', role='supervisor', admin_token=dev, password='test-supervisor')
        sid = post('waveform/open', admin_token=dev, detecting=False)['session_id']
        started = call('start', session_id=sid)
        post('video/detection/start', session_id=sid)
        for _ in range(3):
            post('video/next', session_id=sid)
        frame = call('preview', session_id=sid)
        assert frame['mask'] == 3 and frame['mapping'] == ['X1', 'Y1', '']
        assert len(base64.b64decode(frame['values'])) == frame['frames'] * 2 * 4 > 0
        post('video/detection/stop', session_id=sid)
        assert call('status')['state'] == 'recording'
        post('video/detection/start', session_id=sid)
        call('stop', id=started['id'])
        assert finished(c.app.state.recorder)['state'] == 'complete'
        key = call('list')[0]['id']
        rec = call('open', id=key)
        params = {'handle': rec['handle'], 'start': 0, 'count': 100}
        assert rec['window_s'] == .08 and rec['recorded_scale']
        fixed = call('view', mode='xy', recorded_scale=True, **params)
        assert fixed['display']['bounds'] == [-3, 3, -.2, 2.2]
        assert rec['display_window_ms'] == 80
        replay = call('view', mode='monitor', **params)
        assert replay['display']['viewport']['span'] == 100
        assert replay['cursor'] and replay['display']['reset']
        original = post('waveform/acquisition/status', session_id=sid)['frame_index']
        for _ in range(4):
            assert call('view', mode='xy', **params)['count'] == 100
        call('export', **params)
        time.sleep(0.15)
        assert (
            post('waveform/acquisition/status', session_id=sid)['frame_index']
            > original
        )
        assert post('video/next', session_id=sid)['detecting']
        post('users/logout', admin_token=dev)
        sup = post('users/login', username='supervisor', password='test-supervisor')['admin_token']
        for route, body in [
            ('status', {}),
            ('preview', {'session_id': sid}),
            ('list', {}),
            ('start', {'session_id': sid}),
            ('stop', {'id': key}),
            ('open', {'id': key}),
            ('view', dict(params, mode='crt')),
            ('export', params),
        ]:
            for token in [sup, dev, 'invalid']:
                assert (
                    c.post(
                        '/api/recordings/' + route, json=dict(body, admin_token=token)
                    ).status_code
                    == 403
                )
        logs = post('users/operations', admin_token=sup, limit=100)['rows']
        assert any(r['action'] == '开始原始录制' and r['status'] == 200 for r in logs)
        assert all(dev not in str(r) and key not in str(r) for r in logs)
    with TestClient(create_app()) as c:
        new = c.post('/api/users/login', json={'username':'admin', 'password': 'phase-two-test'}).json()[
            'admin_token'
        ]
        entries = c.post('/api/recordings/list', json={'admin_token': new}).json()
        assert entries[0]['id'] == key and entries[0]['complete']


def test_offline_stop_and_index_removal(tmp_path):
    hub = RecordingHub(tmp_path)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    hub.attach(reader)
    key = hub.start(reader, False)['id']
    reader.publish(chunk(0))
    reader.offline = True
    assert hub.status()['disconnected']
    hub.stop(key)
    state = finished(hub)
    assert state['state'] == 'partial' and state['reason'] == 'acquisition_gap'
    lib = PlaybackLibrary(tmp_path)
    rec = lib.open(key, None)
    (tmp_path / key / 'capture_index.bin').unlink()
    with pytest.raises(ValueError):
        lib.read(rec['handle'], 0, 100)
    with pytest.raises(ValueError):
        lib.open(key, None)


def test_no_false_bridge_inside_decimated_time_pixel():


    data = np.ones((12000, 2), dtype='f4')
    data[:4, 0] = -1
    params = SimpleNamespace(mode='split', channels=['X1'], start=0)
    result = render(
        (
            data,
            ('X1', 'Y1'),
            20000,
            np.array([[0, 4, 0], [4, len(data) - 4, 1]]),
            0,
            [4],
            False,
        ),
        params,
    )
    assert result['display']['cuts'] == [4]
    np.testing.assert_array_equal(np.frombuffer(base64.b64decode(result['display']['values']),'<f4'),data[:,0])


def test_shutdown_publishes_only_flushed_data(tmp_path):
    hub = RecordingHub(tmp_path)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    hub.attach(reader)
    key = hub.start(reader, False)['id']
    for i in range(10):
        reader.publish(chunk(i))
    hub.shutdown()
    assert not hub.worker.is_alive() and hub.status()['state'] == 'complete'
    assert PlaybackLibrary(tmp_path).open(key, None)['frames'] == 3000


def test_local_segment_needs_published_manifest(tmp_path):
    key, _ = fixture(tmp_path)
    lib = PlaybackLibrary(tmp_path)
    part = tmp_path / key / 'part_0002.zwraw'
    whole = lib.open(None, str(part))
    assert whole['segments'] == 6 and whole['indexed'] and whole['unit'] == 'a.u.'
    (part.parent / 'metadata.json').unlink()
    with pytest.raises(ValueError):
        lib.open(None, str(part))


def test_limit_preserves_readable_prefix(tmp_path):
    hub = RecordingHub(tmp_path)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    hub.attach(reader)
    key = hub.start(reader, False)['id']
    # 用极低的合成速率压缩 24 小时边界测试。
    for i in range(2):
        reader.publish(chunk(i, rate=0.005))
    state = finished(hub)
    assert state['state'] == 'partial' and state['reason'] == 'archive_limit'
    assert PlaybackLibrary(tmp_path).open(key, None)['frames'] == 300


def test_interrupted_segment_never_publishes(tmp_path, monkeypatch):
    def fail_ack(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
        else:
            raise OSError('injected flush failure')
        original(self)

    original = writer.ArchiveWriter._finish
    monkeypatch.setattr(writer.ArchiveWriter, '_finish', fail_ack)
    hub = RecordingHub(tmp_path)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    hub.attach(reader)
    key = hub.start(reader, False)['id']
    reader.publish(chunk(0))
    hub.stop(key)
    assert finished(hub)['reason'] == 'write_failed'
    assert not (tmp_path / key / 'metadata.json').exists()
    assert reader.take(0)[0].sequence == 0


def test_shared_preview_is_non_consuming_and_does_not_replay_offline_blocks(tmp_path):
    hub = RecordingHub(tmp_path)
    reader = Acquisition(VideoSourceSettings(
        kind='hantek', scan_channel='X2', beam_channel='X1', ttlb_channel='Y2'))
    hub.attach(reader)
    assert hub.status()['hardware_connected']
    assert hub.latest(reader, 0) is None
    hub.start(reader, False)
    block = chunk(0, cols=3)
    hub.offer(reader, block)
    snap = hub.latest(reader, 0)
    assert snap['mask'] == 13 and snap['mapping'] == ['X2', 'X1', 'Y2']
    assert snap['values'] is block.samples and not snap['values'].flags.writeable
    assert hub.latest(reader, snap['serial']) is None
    assert hub.latest(reader, 0)['values'] is block.samples
    hub.stop(hub.status()['id'])
    key = finished(hub)['id']
    lib = PlaybackLibrary(tmp_path)
    handle = lib.open(key, None)['handle']
    assert lib.read(handle, 0, 300)[0].tobytes() == snap['values'].tobytes()
    reader.offline = True
    assert hub.latest(reader, 0) == {'offline': True}
    reader.offline = False
    reader.restarts += 1
    assert hub.latest(reader, 0) is None
    hub.detach(reader)
    assert not hub.status()['hardware_connected']
    with pytest.raises(ValueError):
        hub.latest(reader, 0)


def test_collector_single_channel_time_review_keeps_detector_strict(tmp_path):
    from zhuru_wave_backend.services.collector_recording import HEADER, CollectorRecording
    path = tmp_path / 'part_0001.zwraw'
    samples = np.arange(1000, dtype='<f4')
    path.write_bytes(HEADER.pack(b'ZWRAW01\0', 1, 8, 1, 1, 20000, 0, len(samples), 42, b'') + samples.tobytes())
    manifest = tmp_path / 'metadata.json'
    manifest.write_text(json.dumps(dict(format='zwraw-v1', actual_rate_hz=20000, channel_mask=8,
        segments=[dict(file=path.name, frames=len(samples), start_index=0)])))
    (tmp_path / 'crt_display_settings.json').write_text(json.dumps(
        dict(format='nv6200a-crt-display-v1', xChannel=0, yChannel=1)))
    lib = PlaybackLibrary(tmp_path)
    rec = lib.open(None, str(manifest), physical=True)
    assert rec['channels'] == ['Y2'] and rec['y'] == rec['ttl'] == ''
    assert np.array_equal(lib.read(rec['handle'], 0, len(samples))[0][:, 0], samples)
    with pytest.raises(ValueError):
        CollectorRecording(path)


def test_recorded_scale_is_bound_to_original_physical_axes(tmp_path):
    key, _ = fixture(tmp_path, hardware=True)
    library = PlaybackLibrary(tmp_path)
    manifest = tmp_path / key / 'metadata.json'
    metadata = json.loads(manifest.read_text())
    assert metadata['raw_window_s'] == .5
    metadata.update(bounds=[-5, 6, -1, 4], raw_window_s=.32)
    manifest.write_text(json.dumps(metadata))
    rec = library.open(key, None)
    assert rec['window_s'] == .32 and rec['recorded_scale']
    assert library.display_bounds(rec['handle'], 'X2', 'X1') == (-5, 6, -1, 4)
    assert library.display_bounds(rec['handle'], 'X1', 'X2') is None
    metadata.update(bounds=[0, 0, -1, 4], raw_window_s='bad')
    manifest.write_text(json.dumps(metadata))
    old = library.open(key, None)
    assert old['window_s'] == .5 and not old['recorded_scale']


def test_fixed_xy_view_gates_visible_points_and_preserves_gaps():
    data = np.array([[0, 1, 0], [.1, 1, .2], [.2, 1, .19],
                     [9, 0, 0], [.3, 0, .1]], dtype='<f4')
    original = data.copy()
    window = (data, ['X1', 'Y1', 'X2'], 100, None, 0, [3], False)
    req = SimpleNamespace(mode='xy', x='X1', y='Y1', ttl='X2', start=0)
    bounds = (-3, 3, -.2, 2.2)
    disp = render(window, req, bounds=bounds)['display']
    assert disp['bounds'] == bounds
    path = base64.b64decode(disp['batches'][0]['paths'][0])
    assert path[-3:] == bytes([0, 1, 0])
    np.testing.assert_array_equal(np.frombuffer(path[:-3], '<f4').reshape(-1, 2), data[[0, 2, 4], :2])
    np.testing.assert_array_equal(data, original)


def test_monitor_replay_matches_import_and_recovers_from_stale_cursor(tmp_path):
    from zhuru_wave_backend.services.recording_session import RecordingSession
    from zhuru_wave_backend.services.scope_data import DisplayWindow
    from zhuru_wave_backend.services.waveform_pipeline import WaveformPipeline

    key, blocks = fixture(tmp_path, hardware=True)
    lib = PlaybackLibrary(tmp_path)
    data = lib.open(key, None)
    assert data['display_window_ms'] == 250
    source = VideoSourceSettings(scan_channel='X2', beam_channel='X1', ttlb_channel='Y1',
                                 import_window_ms=40)
    req = SimpleNamespace(handle=data['handle'], x=data['x'], y=data['y'], ttl=data['ttl'],
                          count=800, cursor=None, start=0)
    root = tmp_path / key
    rec = RecordingSession(root / 'part_0001.zwraw', source, manifest=root / 'metadata.json', external=True)
    try:
        pipe = WaveformPipeline(source, rec.frames / rec.rate, recording=rec, hi=rec.frames)
        cap = SimpleNamespace(source=source, pipeline=pipe, index=1)
        monitor = DisplayWindow(track=True)
        for index, start in [(1, 0), (2, 667)]:
            cap.index, req.start = index, start
            expected = monitor.offline(cap)
            frame = lib.monitor(req)
            assert frame['display'] == dict(expected, unit='V')
            assert frame['display']['reset'] == (index == 1)
            if index == 1:
                stale = frame['cursor']
                # 录制量程外的有效点仍参与居中和扩展，TTLB 高电平不参与。
                samples = np.concatenate([b.samples for b in blocks])[:800]
                visible = samples[samples[:, 1] < .2]
                ranges = [row for b in expected['batches'] for row in b['ranges']]
                assert min(r[2] for r in ranges) == visible[:, 0].min() < source.beam_min
            req.cursor = frame['cursor']
        req.cursor, req.start = stale, 700
        assert lib.monitor(req)['display']['reset']
        req.cursor, req.start = None, 0
        cap.index = 1
        assert lib.monitor(req)['display'] == dict(DisplayWindow(track=True).offline(cap), unit='V')
        req.ttl = req.x
        with pytest.raises(ValueError):
            lib.monitor(req)
    finally:
        rec.close()
        lib.close()
