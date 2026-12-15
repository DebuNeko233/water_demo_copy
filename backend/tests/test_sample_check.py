"""原始窗口判定：通过项目的同步采样、桌面接口和异常归档做回归。"""

from dataclasses import asdict

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_monitor_phase_one import LAYOUT, post
from test_waveform_pipeline import session  # noqa: F401

from sample_backend.main import create_app
from sample_backend.services.acquisition import Chunk
from sample_backend.services.live_wave_capture import LiveWaveCapture
from sample_backend.services.raw_signal_simulation import generate
from sample_backend.services.sample_check.settings import SampleSettings
from sample_backend.services.sample_check.stability import nesting
from sample_backend.services.sample_check.stream import SampleStream
from sample_backend.services.video_source import VideoSourceSettings
from sample_backend.services.waveform_pipeline import WaveformPipeline
from sample_backend.services.waveform_profile import WaveProfile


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
        ('speed', 'speed_change'),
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
    elif case == 'speed':
        part[:, 1:] = generate('normal', 2026, 4, 12500)[:40000, 1:]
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
    if case == 'speed':
        assert rows[4]['span_change'] < 0.01
    if case == 'drop':
        assert not any(r['hit'] for r in analyze(data, base_drop=25))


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
    assert analyze(data, timeout_s=3)[5]['status'] == 'NG'
    data[20000:70000, 2] = 0.2
    assert analyze(data)[6]['phase'] == 'timeout'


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
    assert WaveProfile(settings={}).settings.raw_check.mode == 'observe'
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
            for r in packet['samples'] + [packet['result']]:
                rows.extend(r['raw_check']['windows'])
                assert r['status'] == r['raw_check']['status']
        assert [r['status'] for r in rows] == ['WARMUP', 'OK', 'WARMUP', 'NG', 'NG', 'NG', 'OK', 'OK']
        c.app.state.incidents.jobs.join()
        (event,) = post(c, 'incidents/list', admin_token=token)['rows']
        detail = post(c, 'incidents/detail', admin_token=token, id=event['id'])
        assert detail['rules']['raw_check']['mode'] == 'decide'
        assert detail['wave']['geometry'] == [30000, 40000]
        assert detail['regions'] == []
        assert detail['raw_check']['stability_hit']
        post(c, 'video/seek', session_id=sid, time_s=2, admin_token=token)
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
        assert result['reason'] == 'ACQUISITION_CONTINUITY_UNVERIFIED'
        assert result['raw_check']['quality'] == 'trigger_gap'
        assert result['status'] == 'UNKNOWN'


@pytest.mark.parametrize('mode', ['observe', 'off', 'decide'])
def test_failure_isolation(mode, monkeypatch):
    def fail(*args):
        raise RuntimeError('injected')

    monkeypatch.setattr('sample_backend.services.sample_check.stream.evaluate', fail)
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
