"""真实 ZWRAW v1 布局，物理通道 Y/TTLB/X，采集边界和文件边界刻意错开。"""
from dataclasses import asdict
import json
import shutil

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.collector_recording import HEADER
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.recording_metadata import inspect_recording
from zhuru_wave_backend.services.video_source import VideoSourceSettings, VideoSourceStore
from zhuru_wave_backend.services.waveform_detection import WaveLayout


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path/'app'))
    root = tmp_path/'input'
    root.mkdir()
    i = np.arange(1031)
    samples = np.column_stack([i/1000, np.where(i%4, 0., .2),
                               np.where(i%20 < 10, -1., 1.)]).astype('<f4')
    parts = []
    for j, (lo, hi) in enumerate(((0, 317), (317, 1000), (1000, 1031))):
        name = f'part_{j+1:04}.zwraw'
        header = HEADER.pack(b'ZWRAW01\0', 1, 7, 3, 1, 1000., lo, hi-lo, 123, bytes(8))
        (root/name).write_bytes(header+samples[lo:hi].tobytes())
        parts.append(dict(file=name, start_index=lo, frames=hi-lo))
    manifest = root/'metadata.json'
    manifest.write_text(json.dumps(dict(format='zwraw-v1', channel_names=['Y', 'TTLB', 'X'],
                                        channel_mask=7, segments=parts, total_frames=1031,
                                        source='hantek_sdk_direct_normal', actual_rate_hz=1000,
                                        hardware_volts_per_div=[1, .5, .5, .5])))
    index = np.array([[0, 320, 1000], [320, 700, 1900], [1020, 11, 2034]], dtype='<u8')
    (root/'capture_index.bin').write_bytes(b'ZWIDX01\0'+index.tobytes())
    return manifest, samples


def save(path, **kwargs):
    return VideoSourceStore().save(VideoSourceSettings(kind='csv', **kwargs),
                                   csv_path=str(path), recording_part='*')


def test_cross_segment_global_rows_ttl_restart_seek_and_cleanup(session):
    path, original = session
    _, info = inspect_recording(path, '*')
    assert info['part'] == '*' and info['duration_s'] == 1.031
    save(path, recording_start_s=.3, recording_duration_s=.6)
    shutil.rmtree(path.parent)
    store = VideoSourceStore()
    cap = RawWaveCapture(store.current())
    try:
        assert cap.duration_s == .6
        blocks = list(cap.recording.blocks(300, 900))
        assert [b.start for b in blocks] == [300, 317]
        assert blocks[1].triggers.tolist() == [[0, 320, 1000], [320, 700, 1900]]
        np.testing.assert_array_equal(np.vstack([b.samples for b in blocks]), original[300:900])
        frame = cap.read()[1]
        s = cap.summary
        assert (s['start_index'], s['samples'], s['valid'], s['triggers']) == (300, 34, 25, 2)
        assert s['host_first_ms'] == 1000 and s['host_last_ms'] == 1900
        assert s['period_s'] is None  # 跨触发的两次上穿不能拼成一个周期。
        assert cap.pipeline.density.sum() == 375
        assert cap.advance() and cap.summary["period_s"] is None  # 334..366 只有一次上穿。
        assert cap.read()[0] and cap.summary['period_s'] == pytest.approx(.02)
        assert cap.seek(0)
        np.testing.assert_array_equal(frame, cap.read()[1])
        assert cap.summary == s
    finally:
        cap.release()
    store.save(store.current().model_copy(update={'recording_start_s': .45}))
    store.save(VideoSourceSettings(kind='demo'))
    assert not list((store.path.parent/'raw').iterdir())


@pytest.mark.parametrize('fault', ['magic', 'truncated', 'zero', 'gap', 'overlap', 'coverage',
                                  'timestamp', 'rate', 'missing', 'nonfinite', 'wrong_total'])
def test_reject_corruption_and_keep_source(session, fault):
    path, _ = session
    previous = save(path)
    store = VideoSourceStore()
    before = set((store.path.parent/'raw').iterdir())
    ix = path.with_name('capture_index.bin')
    raw = bytearray(ix.read_bytes())
    if fault == 'magic':
        raw[0] = 0
    elif fault == 'truncated':
        raw.pop()
    elif fault in ('gap', 'overlap', 'zero', 'coverage'):
        rows = np.frombuffer(raw, offset=8, dtype='<u8').reshape(-1, 3)
        if fault == 'zero':
            rows[1, 1] = 0
        elif fault == 'coverage':
            rows[-1, 1] = 10
        else:
            rows[1, 0] = 319 if fault == 'overlap' else 321
    elif fault == 'wrong_total':
        path.write_text(json.dumps({**json.loads(path.read_text()), 'total_frames': 1000}))
    else:
        part = path.with_name('part_0002.zwraw')
        if fault == 'missing':
            part.unlink()
        else:
            data = bytearray(part.read_bytes())
            if fault == 'nonfinite':
                data[-4:] = np.float32(np.nan).tobytes()
            else:
                fields = list(HEADER.unpack_from(data))
                fields[8 if fault == 'timestamp' else 5] = 999
                HEADER.pack_into(data, 0, *fields)
            part.write_bytes(data)
    ix.write_bytes(raw)
    with pytest.raises(ValueError):
        save(path)
    assert VideoSourceStore().current() == previous
    assert before == set((store.path.parent/'raw').iterdir())


@pytest.mark.parametrize('width', [.02, .033, .04, .5, 2.])
def test_exactly_once_and_rolling_counts(session, width):
    path, original = session
    cap = RawWaveCapture(save(path, raw_window_s=width))
    pos = 0
    try:
        while cap.read()[0]:
            s = cap.summary
            assert s['start_index'] == pos
            assert s['samples'] > 0
            stop = pos+s['samples']
            assert s['valid'] == (original[pos:stop, 1] < .2).sum()
            lo = s['geometry_start']
            hi = lo+s['geometry_samples']
            assert cap.pipeline.density.sum() == (original[lo:hi, 1] < .2).sum()
            assert cap.pipeline.density.min() == 0
            pos = stop
        assert pos == len(original)
    finally:
        cap.release()


def test_20ms_gap_and_order_information():
    i = np.arange(10000)
    values = np.column_stack([i/10000, (i%400 >= 200).astype(float), np.ones(len(i))])
    cap = RawWaveCapture(VideoSourceSettings(kind='csv', raw_window_s=.02), calibration_data=values)
    means = []
    while cap.read()[0]:
        means.append(cap.summary['mean_scan'])
    assert means == [0., 1.]*25
    results = []
    for pattern in ('A'*25+'B'*25, 'AB'*25, 'A'*49+'B'):
        values = np.column_stack([np.arange(5000)/10000,
                                  np.repeat([float(ch == 'B') for ch in pattern], 100), np.ones(5000)])
        cap = RawWaveCapture(VideoSourceSettings(kind='csv'), calibration_data=values)
        first = cap.read()[1]
        hits = cap.summary['peak_hits']
        means = [cap.summary['mean_scan']]
        while cap.read()[0]:
            means.append(cap.summary['mean_scan'])
            assert not cap.summary['geometry_updated']
        results.append((first, hits, means))
    assert all(np.array_equal(r[0], results[0][0]) for r in results)
    assert [r[1] for r in results] == [2500, 2500, 4900]
    assert len({tuple(r[2]) for r in results}) == 3


def test_http_batch_no_hsv_frozen_history_warmup(session, monkeypatch):
    path, _ = session
    def fail(*args):
        raise AssertionError('原始波形不应经 HSV 反向识别')
    monkeypatch.setattr('zhuru_wave_backend.services.waveform_detection.extract_trace', fail)
    with TestClient(create_app()) as c:
        def post(route, **body):
            response = c.post('/api/'+route, json=body)
            assert response.status_code == 200, response.text
            return response.json()
        token = post('users/setup', password='SessionCheck123')['admin_token']
        preview = post('video/source/recording-info', admin_token=token, path=str(path), part='*')
        assert preview['duration_s'] == 1.031
        post('video/source/save', admin_token=token, source=dict(kind='csv', recording_duration_s=.2),
             csv_path=str(path), recording_part='*')
        assert post('video/snapshot', admin_token=token)['display']['batches']
        layout = asdict(WaveLayout(640, 480, 320, 72, 192, 360, 256, 220, 140))
        post('waveform/profile/save', admin_token=token, profile={'layout': layout})
        opened = post('waveform/open', detecting=True)
        sid = opened['session_id']
        batch = post('video/next', session_id=sid, batch_frames=4)
        results = [opened['frame']['result'], *batch['samples'], batch['result']]
        assert [r['signal']['start_index'] for r in results] == [0, 34, 67, 100, 134]
        assert all(r['status']=='WARMUP' and r['continuity_unverified'] and r['abnormal_run_s']==0 for r in results)
        assert len(results[-1]['history']) == 1
        assert sum(r['signal']['geometry_updated'] for r in results) == 1
        assert post('video/seek', admin_token=token, session_id=sid, time_s=.08)['result']['signal']['geometry_updated']


def test_missing_index_manual_channels_and_rail_hint(session):
    path, _ = session
    path.with_name('capture_index.bin').unlink()
    part = path.with_name('part_0001.zwraw')
    with part.open('r+b') as stream:
        stream.seek(HEADER.size + 2*4)
        stream.write(np.float32(-128*4/255).tobytes())
    source = VideoSourceStore().save(VideoSourceSettings(
        kind='csv', scan_channel='X2', beam_channel='X1', ttlb_channel='Y1'),
        csv_path=str(path), recording_part='*', manual_channels=True)
    cap = RawWaveCapture(source)
    try:
        assert cap.advance() and cap.continuity_unverified
        assert cap.summary['triggers'] is None and cap.summary['period_s'] is None
        assert cap.summary['rail_samples'] == 1
        assert cap.summary['valid'] == 25
    finally:
        cap.release()


def test_single_segment_retains_global_trigger_indices(session):
    path, _ = session
    cfg = VideoSourceStore().save(VideoSourceSettings(kind='csv'), csv_path=str(path),
                                  recording_part='part_0002.zwraw')
    cap = RawWaveCapture(cfg)
    try:
        assert cap.advance()
        assert cap.summary['start_index'] == 317
        assert cap.summary['triggers'] == 2
        assert cap.summary['host_last_ms'] == 1900
    finally:
        cap.release()


def test_session_failed_config_commit_and_unlisted_entry(session, monkeypatch):
    path, _ = session
    source = save(path)
    store = VideoSourceStore()
    before = set((store.path.parent/'raw').iterdir())
    foreign = path.with_name('part_0999.zwraw')
    shutil.copyfile(path.with_name('part_0001.zwraw'), foreign)
    with pytest.raises(ValueError, match='不匹配'):
        inspect_recording(foreign, '*')
    def fail_replace(*args):
        raise OSError('disk full')
    monkeypatch.setattr('zhuru_wave_backend.services.video_source.os.replace', fail_replace)
    with pytest.raises(OSError):
        save(path)
    assert before == set((store.path.parent/'raw').iterdir())
    assert VideoSourceStore().current() == source


def test_contiguous_period_survives_file_split(session):
    path, _ = session
    # 上穿分别在 298、318，文件切换在 317，触发边界在 320。
    for name, start, length in [('part_0001.zwraw', 0, 317), ('part_0002.zwraw', 317, 683)]:
        data = np.memmap(path.with_name(name), dtype='<f4', offset=HEADER.size,
                         mode='r+', shape=(length, 3))
        data[:, 2] = np.where((np.arange(length)+start-8) % 20 < 10, -1., 1.)
        data.flush()
        data._mmap.close()
    cap = RawWaveCapture(save(path, recording_start_s=.286))
    try:
        assert cap.advance()
        assert cap.summary['triggers'] == 1
        assert cap.summary['period_s'] == pytest.approx(.02)
    finally:
        cap.release()


def test_raw_part_playback_uses_sibling_trigger_index(session, tmp_path):
    from zhuru_wave_backend.services.playback import PlaybackLibrary
    path, _ = session
    library = PlaybackLibrary(tmp_path/'other')
    item = library.open(None, str(path.with_name('part_0002.zwraw')))
    assert item['indexed'] and item['frames'] == 1031 and item['ttl'] == 'Y1'
    assert item['segments'] == 3
    window = library.read(item['handle'], 300, 50)
    assert window[3][:, 0].tolist() == [0, 320] and window[5] == []
    path.with_name('capture_index.bin').unlink()
    with pytest.raises(ValueError, match='触发索引已丢失'):
        library.read(item['handle'], 0, 50)


@pytest.mark.parametrize('name', ['metadata.json', 'part_0001.zwraw', 'part_0002.zwraw', 'part_0003.zwraw'])
def test_all_entry_points_open_the_same_timeline(session, tmp_path, name):
    from zhuru_wave_backend.services.playback import PlaybackLibrary
    path, original = session
    picked = path.with_name(name)
    _, info = inspect_recording(picked)
    assert info['part'] == '*' and len(info['parts']) == 3 and info['duration_s'] == 1.031
    assert inspect_recording(picked, '*')[1] == info
    library = PlaybackLibrary(tmp_path/'review')
    opened = library.open(None, str(picked))
    assert opened['segments'] == 3 and opened['frames'] == len(original)
    view = library.read(opened['handle'], 302, 749)
    assert view[4] == 302 and not view[5]
    np.testing.assert_array_equal(view[0], original[302:])
    clip = library.export(opened['handle'], 300, 719)
    exported = np.loadtxt(tmp_path/'review'/'exports'/clip['name'], delimiter=',', skiprows=1)
    np.testing.assert_array_equal(exported[:, 0], np.arange(300, 1019))
    np.testing.assert_array_equal(exported[:, 4:].astype('<f4'), original[300:1019])
    saved = VideoSourceStore().save(VideoSourceSettings(kind='csv'), csv_path=str(picked))
    shutil.rmtree(path.parent)
    cap = RawWaveCapture(saved)
    try:
        assert cap.duration_s == 1.031
        np.testing.assert_array_equal(np.vstack([b.samples for b in cap.recording.blocks(0, 1031)]), original)
    finally:
        cap.release()


def test_direct_part_can_switch_to_one_segment_or_reject_incomplete_set(session):
    path, original = session
    picked = path.with_name('part_0002.zwraw')
    first, info = inspect_recording(picked, 'part_0001.zwraw')
    assert first.name == info['part'] == 'part_0001.zwraw' and info['duration_s'] == .317
    saved = VideoSourceStore().save(VideoSourceSettings(kind='csv'), csv_path=str(picked),
                                    recording_part=info['part'])
    cap = RawWaveCapture(saved)
    try:
        assert cap.duration_s == .317
        np.testing.assert_array_equal(cap.recording.values, original[:317])
    finally:
        cap.release()
    first.unlink()
    with pytest.raises(ValueError):
        inspect_recording(picked)
    with pytest.raises(ValueError):
        VideoSourceStore().save(VideoSourceSettings(kind='csv'), csv_path=str(picked))
    assert VideoSourceStore().current().raw_id == saved.raw_id


def test_recorded_loss_resets_once_but_a_segment_boundary_does_not(session):
    path, _ = session
    metadata = json.loads(path.read_text())
    metadata['break_offsets'] = [401]
    path.write_text(json.dumps(metadata))
    with TestClient(create_app()) as client:
        def post(route, **body):
            response = client.post('/api/'+route, json=body)
            assert response.status_code == 200, response.text
            return response.json()
        token = post('users/setup', password='RecordedGap-test-2026')['admin_token']
        post('video/source/save', admin_token=token, source={'kind': 'csv'}, csv_path=str(path))
        layout = asdict(WaveLayout(640, 480, 320, 72, 192, 360, 256, 220, 140))
        post('waveform/profile/save', admin_token=token, profile={'layout': layout})
        opened = post('waveform/open', detecting=True)
        rows = [opened['frame']['result']]
        for _ in range(3):
            packet = post('video/next', session_id=opened['session_id'], batch_frames=6)
            rows.extend([*packet['samples'], packet['result']])
        assert [r['frame_index'] for r in rows if r['reason']=='ACQUISITION_GAP'] == [12]
        assert rows[12]['status']=='UNKNOWN' and rows[12]['abnormal_run_s']==0
        assert rows[13]['status']=='WARMUP'
