"""原始窗口判定：通过项目的同步采样、桌面接口和异常归档做回归。"""

from base64 import b64decode
from dataclasses import asdict
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_monitor_phase_one import LAYOUT, post
from test_waveform_pipeline import session  # noqa: F401

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.acquisition import Chunk
from zhuru_wave_backend.services.live_wave_capture import LiveWaveCapture
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.sample_check.stability import nesting
from zhuru_wave_backend.services.sample_check.stream import SampleStream
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.waveform_pipeline import WaveformPipeline
from zhuru_wave_backend.services.waveform_profile import WaveProfile


def analyze(data, width=0.5, **settings):
    src = VideoSourceSettings(kind='demo', raw_window_s=width)
    pipe = WaveformPipeline(src, len(data) / 10000, data=data)
    st = SampleStream(SampleSettings(mode='decide', **settings))
    rows = []
    for index in range(pipe.count):
        win = pipe.window(index)
        st.feed(pipe, pipe.summarize(win))
        rows.extend(st.finished)
    assert sum(r['end_sample'] - r['first_sample'] for r in rows) == len(data)
    return rows


@pytest.mark.parametrize(
    'case,key',
    [
        ('drop', 'drop_v'),
        ('span', 'span_change'),
        ('double', 'multi_hit'),
        ('notch', 'shape_hit'),
        ('gain', None),
    ],
)
def test_changes(case, key):
    data = generate('normal', 2026, 10, 10000)
    part = data[30000:70000]
    if case == 'drop':
        part[:, 2] -= 0.18
    elif case == 'span':
        part[:, 1] *= 0.83
    elif case == 'double':
        part[:, 1:] = generate('dual_trace', 2026, 4, 10000)[:, 1:]
    elif case == 'notch':
        part[:, 2] = 0.2 + (part[:, 2] - 0.2) * (1 - 0.65 * np.exp(-((part[:, 1] / 0.5) ** 2)))
    else:
        part[:, 2] = 0.2 + 0.6 * (part[:, 2] - 0.2)
    rows = analyze(data)
    if key:
        assert rows[4][key] and rows[4]['status'] == 'NG'
        assert rows[9]['status'] == 'OK'
    else:
        assert all(r['status'] == 'OK' for r in rows[1:])
    if case == 'drop':
        assert not any(r['hit'] for r in analyze(data, base_drop=25))


def test_scan_speed_is_observed_until_explicitly_enabled():
    data = generate('normal', 2026, 10, 10000)
    data[30000:70000, 1:] = generate('normal', 2026, 4, 12500)[:40000, 1:]
    rows = analyze(data)
    assert rows[4]['span_change'] < 0.01 and rows[4]['speed_change'] > 0.15
    for row in rows[3:7]:
        speed = row['checks']['scan_speed']
        assert speed['mode'] == 'observe' and speed['hit']
    assert all(not row['hit'] and row['status'] == 'OK' for row in rows[1:])

    enabled = analyze(data, check_modes={'scan_speed': 'decide'})
    assert enabled[4]['status'] == 'NG' and enabled[9]['status'] == 'OK'


def test_nesting_requires_two_levels():
    normal = [(0, w) for w in np.linspace(0.25, 1, 40)]
    moved = [(0.3 if 0.35 < w < 0.56 else 0, w) for _, w in normal]
    assert not nesting([normal, moved, normal], SampleSettings())['nest_hit']
    assert nesting([moved, normal, moved], SampleSettings())['nest_hit']


def test_changeover_resets_anchor_and_timeout():
    data = generate('normal', 42, 10, 10000)
    data[30000:60000, 2] = 0.2
    data[60000:, 2] -= 0.3
    rows = analyze(data, width=0.02)
    assert [r['phase'] for r in rows[3:6]] == ['changeover'] * 3
    assert [r['status'] for r in rows[6:]] == ['WARMUP', 'OK', 'OK', 'OK']
    assert analyze(data, timeout_s=3, check_modes={'timeout_s': 'decide'})[5]['status'] == 'NG'


def test_changeover_timeout_observed_by_default_until_wave_returns():
    data = generate('normal', 42, 12, 10000)
    data[20000:100000, 2] = 0.2
    rows = analyze(data)
    for seconds, row in enumerate(rows[2:10], 1):
        assert row['baseline_s'] == seconds
        assert row['phase'] == 'changeover' and row['status'] == 'WARMUP' and row['hit'] is None
        check = row['checks']['timeout_s']
        assert check['mode'] == 'observe' and check['hit'] == (seconds >= 5)
    assert rows[10]['baseline_s'] == 0 and rows[11]['status'] == 'OK'

    enabled = analyze(data, check_modes={'timeout_s': 'decide'})
    assert enabled[5]['phase'] == 'changeover'
    assert enabled[6]['phase'] == 'timeout' and enabled[6]['status'] == 'NG'


def test_live_simulation_counts_new_samples_only():
    cap = LiveWaveCapture(VideoSourceSettings(kind='live_demo', raw_window_s=0.5), start=False)
    st = SampleStream(SampleSettings())
    data = generate('normal', 42, 3, 10000)[:, 1:]
    seen = []
    try:
        for i in range(75):
            cap.accept(
                Chunk(i, i * 400, 10000, data[i * 400 : i * 400 + 400], 900 + i * 40, 1 + i * 0.04),
                cap.reader.stats(),
            )
            st.feed(cap.pipeline, cap.summary, True)
            seen.extend(st.finished)
        assert [w['end_sample'] for w in seen] == [10000, 20000, 30000]
        assert seen[-1]['status'] == 'OK'
    finally:
        cap.release()


def test_profile_migration_and_limits():
    assert WaveProfile().settings.raw_check.mode == 'decide'
    assert WaveProfile(settings={}).settings.raw_check.mode == 'decide'
    for bad in ({'mode': 'unknown'}, {'nesting': 0}, {'timeout_s': -2}, {'notch': float('nan')}):
        with pytest.raises(ValueError):
            WaveProfile(settings={'raw_check': bad})


def test_api_raw_decision_batch_seek_and_archive(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        token = post(c, 'users/setup', password='RawChecks-test-2026')['admin_token']
        post(
            c,
            'video/source/save',
            admin_token=token,
            source={
                'kind': 'demo',
                'demo_case': 'intermittent',
                'demo_duration': 8,
                'demo_sample_rate': 10000,
            },
        )
        profile = {'layout': asdict(LAYOUT), 'settings': {'raw_check': {'mode': 'decide'}}}
        post(c, 'waveform/profile/save', admin_token=token, profile=profile)
        opened = post(c, 'waveform/open', detecting=True)
        sid = opened['session_id']
        assert opened['frame']['result']['status'] == 'WARMUP'
        rows = []
        for _ in range(41):
            packet = post(c, 'video/next', session_id=sid, batch_frames=6)
            if packet['ended']:
                break
            results = packet['samples'] + [packet['result']]
            if any(r['status'] == 'NG' for r in results):
                assert packet['display']['protect_crossings'] is True
            for r in results:
                rows.extend(r['raw_check']['windows'])
                assert r['status'] == r['raw_check']['status']
        assert [r['status'] for r in rows] == ['WARMUP', 'OK', 'WARMUP', 'NG', 'NG', 'NG', 'OK', 'OK']
        c.app.state.incidents.jobs.join()
        (event,) = post(c, 'incidents/list', admin_token=token)['rows']
        detail = post(c, 'incidents/detail', admin_token=token, id=event['id'])
        assert detail['rules']['raw_check']['mode'] == 'decide'
        assert detail['wave']['geometry'] == [30000, 40000]
        assert detail['regions'] == [7] and detail['baseline_bad']
        assert detail['hits'] == ['基线下移']
        assert detail['raw_check']['stability_hit']
        replay = post(c, 'incidents/replay', admin_token=token, id=event['id'])
        anchor, = [frame for frame in replay['frames'] if frame['time'] == 0]
        assert anchor['regions'] == [7] and anchor['baseline_bad']
        # 已有旧档未写入原始判定的命中区域。只读时恢复，不改数据库或原始压缩包。
        store = c.app.state.incidents
        with store.connection() as db:
            old = json.loads(db.execute('SELECT info FROM incidents').fetchone()[0])
            old.update(hits=['原始波形'], regions=[], baseline_bad=False)
            db.execute('UPDATE incidents SET info=?', (json.dumps(old),))
        restored = post(c, 'incidents/detail', admin_token=token, id=event['id'])
        assert restored['hits'] == detail['hits'] and restored['regions'] == [7] and restored['baseline_bad']
        with store.connection() as db:
            assert json.loads(db.execute('SELECT info FROM incidents').fetchone()[0]) == old
        seek = post(c, 'video/seek', session_id=sid, time_s=2, admin_token=token)
        assert not seek['display'].get('protect_crossings')
        assert post(c, 'video/next', session_id=sid)['result']['raw_check']['phase'] == 'filling'
        post(c, 'video/detection/stop', session_id=sid)
        assert 'raw_check' not in post(c, 'video/next', session_id=sid)['result']
        post(c, 'video/detection/start', session_id=sid)
        assert post(c, 'video/next', session_id=sid)['result']['status'] == 'WARMUP'


def test_recording_gap_is_not_changeover(request):
    manifest, _ = request.getfixturevalue('session')
    with TestClient(create_app()) as c:
        token = post(c, 'users/setup', password='RawChecks-test-2026')['admin_token']
        post(
            c,
            'video/source/save',
            admin_token=token,
            source={'kind': 'csv'},
            csv_path=str(manifest),
            recording_part='*',
        )
        post(c, 'waveform/profile/save', admin_token=token, profile={'layout': asdict(LAYOUT)})
        sid = post(c, 'waveform/open', detecting=True)['session_id']
        for _ in range(5):
            packet = post(c, 'video/next', session_id=sid, batch_frames=6)
        result = packet['result']
        assert result['continuity_unverified'] and result['reason'] == 'RAW_INVALID'
        assert result['raw_check']['quality'] == 'trigger_gap'
        assert result['status'] == 'UNKNOWN'


@pytest.mark.parametrize('mode', ['observe', 'off', 'decide'])
def test_failure_isolation(mode, monkeypatch):
    def fail(*args):
        raise RuntimeError('injected')

    monkeypatch.setattr('zhuru_wave_backend.services.sample_check.stream.evaluate', fail)
    sc = SampleStream(SampleSettings(mode=mode))
    p = WaveformPipeline(VideoSourceSettings(kind='demo'), 1, data=generate('normal', 42, 1, 10000))
    data = {'status': 'OK', 'algorithms': {}}
    sc.apply(data, p, {'start_index': 0, 'samples': 10000, 'triggers': None}, False)
    assert data['status'] == ('UNKNOWN' if mode == 'decide' else 'OK')
    assert ('raw_check' in data) == (mode != 'off')


def test_review_only_does_not_override_old_rule():
    data = generate('dual_trace', 42, 2, 10000)
    pipe = WaveformPipeline(VideoSourceSettings(kind='demo'), 2, data=data)
    engine = SampleStream(SampleSettings(mode='observe'))
    original = {'status': 'OK', 'reason': '', 'triggered_algorithms': [], 'bad_regions': []}
    for i in range(pipe.count):
        summary = pipe.summarize(pipe.window(i))
        frame = dict(original)
        engine.apply(frame, pipe, summary, False)
    assert frame.pop('raw_check')['status'] == 'NG'
    assert frame == original


def test_sample_changeover_not_resumed_after_gap():
    data = generate('normal', 2026, 10, 10000)
    data[30000:, 2] = 0.2
    pipe = WaveformPipeline(VideoSourceSettings(kind='demo'), 10, data=data)
    engine = SampleStream(SampleSettings(mode='decide'))
    for i in range(pipe.count):
        if 100 <= i < 125:
            continue
        result = engine.feed(pipe, pipe.summarize(pipe.window(i)))
    assert result['phase'] == 'standby'
    assert result['baseline_s'] == 0


def test_indexed_recording_reports_and_archives_confirmed_ng(tmp_path, monkeypatch):
    import json
    from zhuru_wave_backend.services.collector_recording import HEADER
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path/'app'))
    monkeypatch.delenv('ZV_INCIDENT_ARCHIVE', raising=False)
    # 一次异常横跨文件边界。物理列为 BEAM、TTLB、SCAN，测试归档映射。
    data = generate('normal', 42, 9, 10000)
    data[30000:50000, 2] -= .18
    samples = np.column_stack((data[:, 2], np.zeros(len(data)), data[:, 1])).astype('<f4')
    parts = []
    for n, (a, b) in enumerate(((0, 45123), (45123, len(data))), 1):
        name = f'part_{n:04d}.zwraw'
        head = HEADER.pack(b'ZWRAW01\0', 1, 7, 3, 1, 10000., a, b-a, 0, bytes(8))
        (tmp_path/name).write_bytes(head + samples[a:b].tobytes())
        parts.append(dict(file=name, start_index=a, frames=b-a))
    meta = dict(format='zwraw-v1', channel_names=['BEAM', 'TTLB', 'SCAN'], channel_mask=7,
                actual_rate_hz=10000, total_frames=len(data), segments=parts)
    (tmp_path/'metadata.json').write_text(json.dumps(meta))
    index = np.array([(i, 1000, i//10) for i in range(0, len(data), 1000)], dtype='<u8')
    (tmp_path/'capture_index.bin').write_bytes(b'ZWIDX01\0' + index.tobytes())
    # 模拟已保存为仅观察的旧工位。直接重启并打开，不重新保存检测配置。
    profile = tmp_path/'app'/'waveform'/'profile.json'
    profile.parent.mkdir(parents=True)
    profile.write_text(json.dumps({'version': 4, 'layout': asdict(LAYOUT),
                                   'settings': {'raw_check': {'mode': 'observe', 'base_drop': 7.5}}}))
    with TestClient(create_app()) as c:
        token = post(c, 'users/setup', password='RawChecks-test-2026')['admin_token']
        post(c, 'video/source/save', admin_token=token, source={'kind': 'csv'},
             csv_path=str(tmp_path/name))
        current = c.get('/api/waveform/profile').json()
        assert current['settings']['raw_check']['mode'] == 'decide'
        assert current['settings']['raw_check']['base_drop'] == 7.5
        assert current['settings']['role_reference'] == []
        opened = post(c, 'waveform/open', detecting=True)
        results = [opened['frame']['result']]
        while len(results) < 270:
            packet = post(c, 'video/next', session_id=opened['session_id'], batch_frames=6)
            assert not packet['ended']
            results.extend([*packet['samples'], packet['result']])
        assert all(r['continuity_unverified'] and r['status'] == r['raw_check']['status']
                   for r in results)
        assert results[90]['status'] == results[-1]['status'] == 'OK'
        # 基线下移时警戒框保持原位，原始电压报警仍独立生效。
        guard = results[0]['active_layout']['baseline']
        assert guard['y'] == results[0]['tracked_bounds'][1] + 4
        assert all(r['active_layout']['baseline'] == guard for r in results)
        assert c.get('/api/waveform/profile').json()['layout'] == asdict(LAYOUT)
        assert results[90]['algorithms']['contour']['mode'] == 'observe'
        assert results[90]['algorithms']['contour']['reason'] == 'REFERENCE_REQUIRED'
        alarms = [r for r in results if r['status'] == 'NG']
        assert alarms and all(r['triggered_algorithms'] == ['raw_check'] for r in alarms)
        assert alarms[-1]['abnormal_run_s'] >= 1
        c.app.state.incidents.jobs.join()
        page = post(c, 'incidents/list', admin_token=token)
        assert not page['failed']
        event, = page['rows']
        assert event['outcome'] == 'recovered' and event['evidence'] == 'complete'
        query = dict(admin_token=token, id=event['id'])
        detail = post(c, 'incidents/detail', **query)
        assert detail['continuity_unverified'] and detail['wave']['geometry'] == [40000, 50000]
        bundle, = c.app.state.incidents.root.glob('*.tar.zst')
        imported = post(c, 'recordings/open', admin_token=token, selected=str(bundle))
        assert imported['indexed'] and imported['ttl'] == 'Y1' and imported['x'] == 'X2'
        replay = c.app.state.playback.read(imported['handle'], 0, 10000)
        np.testing.assert_array_equal(replay[0], samples[40000:50000])
        np.testing.assert_array_equal(replay[3], index[40:50] - [40000, 0, 0])
        for offset in [0, 5123, 9999]:
            v = post(c, 'incidents/view', **query, start=offset, count=10, cursor=0, mode='split')
            assert v['sample'] == 40000 + offset
            np.testing.assert_allclose([v['scan'], v['beam']], data[40000+offset, 1:])


def test_hardware_confirmed_window_archives_once_and_gap_resets(tmp_path):
    import time
    from zhuru_wave_backend.services.incident_store import IncidentStore
    from zhuru_wave_backend.services.video_stream import PythonVideoStream
    from zhuru_wave_backend.services.waveform_detection import WaveformDetector
    store = IncidentStore(tmp_path/'incidents')
    stream = PythonVideoStream(incidents=store)
    cfg = WaveProfile(layout=LAYOUT).settings
    cap = LiveWaveCapture(VideoSourceSettings(kind='hantek', scan_channel='Y1',
                                             beam_channel='X1', ttlb_channel='X2'), start=False)
    cap.trace_enabled = False
    stream._source_kind = 'hantek'
    stream._cap = cap
    stream._detector = WaveformDetector(LAYOUT, cfg)
    stream._sample_stream = SampleStream(cfg.raw_check)
    data = generate('normal', 42, 7, 10000)
    data[30000:60000, 2] -= .2
    samples = np.column_stack((data[:, 2], data[:, 1], np.zeros(len(data)))).astype('<f4')
    samples[40999:41002, 2] = 1  # 消隐跨触发边界，分轨仍应能读到全部原始点。

    def step(i):
        chunk = Chunk(i, i*1000, 10000, samples[i*1000:(i+1)*1000], i*100, time.monotonic())
        cap.accept(chunk, cap.reader.stats())
        return stream._next_locked(with_preview=False, received=True)['result']

    try:
        results = [step(i) for i in range(61)]
        assert results[20]['status'] == 'OK'
        assert results[50]['status'] == results[60]['status'] == 'NG'
        assert results[60]['abnormal_run_s'] == 1
        gap = step(62)
        assert gap['status'] == 'UNKNOWN' and gap['reason'] == 'ACQUISITION_GAP'
        assert step(63)['status'] == 'WARMUP'
        store.jobs.join()
        event, = store.page(None, 5)['rows']
        assert event['outcome'] == 'interrupted' and event['evidence'] == 'complete'
        view = store.view(event['id'], 0, 10000, 'split', 20)
        from zhuru_wave_backend.services.playback import PlaybackLibrary
        library = PlaybackLibrary(tmp_path/'recordings')
        try:
            bundle, = store.root.glob('*.tar.zst')
            imported = library.open(None, str(bundle))
            assert imported['indexed'] and imported['x'] == 'Y1' and imported['ttl'] == 'X2'
            replay = library.read(imported['handle'], 0, 10000)
            np.testing.assert_array_equal(replay[0], samples[40000:50000])
            np.testing.assert_array_equal(replay[3][:, 2], np.arange(4000, 5000, 100))
        finally:
            library.close()
        assert view['sample'] == 40020 and view['count'] == 10000
        assert view['display']['cuts'] == list(range(1000, 10000, 1000))
        xy = store.view(event['id'], 990, 40, 'xy', 0)['display']
        assert xy['protect_crossings'] and xy['sample_rate'] == 10000
        path = b64decode(xy['batches'][0]['paths'][0])
        assert len(path) == 37*9 and path[-37:][9] == 0
        measured = np.frombuffer(path, dtype='<f4', count=37*2).reshape(-1, 2)
        np.testing.assert_allclose(measured, data[np.r_[40990:40999, 41002:41030], 1:])
        np.testing.assert_allclose([view['scan'], view['beam']], data[40020, 1:])
        assert not store.failed
    finally:
        stream.close()
        store.shutdown()
