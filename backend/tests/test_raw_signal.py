"""覆盖数值仿真、质量拒绝、时间连续性和真实 API/会话。"""
import numpy as np
import pytest
from fastapi.testclient import TestClient
from account_client import sign_in

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.raw_signal_detection import analyze, calibrate, read_csv, validate, write_csv
from zhuru_wave_backend.services.raw_signal_session import RawSignalSession, demo_reference
from zhuru_wave_backend.services.raw_signal_simulation import generate


@pytest.mark.parametrize('seed', [7, 2026, 87])
@pytest.mark.parametrize('case', ['normal', 'noise', 'small_shift'])
def test_normal_perturbations(case, seed):
    windows = analyze(generate(case, seed=seed), demo_reference())
    assert len(windows) == 6
    assert {w['state'] for w in windows} == {'REFERENCE_LIKE'}


@pytest.mark.parametrize(('case', 'reason'), [
    ('center_shift', 'outer_center'), ('inner_shift', 'inner_center'),
    ('baseline_down', 'baseline'), ('beam_drop', 'beam_height'), ('ripple', 'ripple'),
    ('scan_gain', 'scan_amplitude'), ('frequency', 'scan_frequency'),
    ('delay', 'direction_gap'), ('signal_loss', 'beam_height'),
])
def test_persistent_anomalies(case, reason):
    windows = analyze(generate(case, seed=2026), demo_reference())
    assert windows[0]['state'] == 'SUSPECT'
    assert all(w['state'] == 'ALARM' and reason in w['reasons'] for w in windows[1:])


def test_onset_recovery_and_partial_window():
    windows = analyze(generate('intermittent', duration=6.3), demo_reference())
    assert [w['state'] for w in windows] == [
        'REFERENCE_LIKE', 'REFERENCE_LIKE', 'SUSPECT', 'ALARM',
        'REFERENCE_LIKE', 'REFERENCE_LIKE', 'UNASSESSABLE']
    assert not windows[-1]['complete']


@pytest.mark.parametrize('fault', ['nan', 'inf', 'duplicate', 'reversed', 'gap'])
def test_invalid_timestamps_and_samples(fault):
    data = generate(duration=1)
    if fault == 'nan': data[100, 2] = np.nan
    if fault == 'inf': data[100, 1] = np.inf
    if fault == 'duplicate': data[100, 0] = data[99, 0]
    if fault == 'reversed': data = data[::-1]
    if fault == 'gap': data = np.delete(data, np.arange(100, 120), axis=0)
    with pytest.raises(ValueError): validate(data)


def test_flat_scan_and_short_reference_do_not_produce_normal():
    data = generate()
    data[:, 1] = 0
    assert {w['state'] for w in analyze(data, demo_reference())} == {'UNASSESSABLE'}
    with pytest.raises(ValueError): calibrate(data)
    with pytest.raises(ValueError): calibrate(generate(duration=3))


def test_generation_is_reproducible_and_csv_roundtrips():
    data = generate(seed=456)
    np.testing.assert_array_equal(data, generate(seed=456))
    np.testing.assert_allclose(read_csv('\ufeff' + write_csv(data)), data, rtol=1e-8, atol=1e-9)
    with pytest.raises(ValueError): read_csv('scan,beam\n1,2\n')


def test_plot_keeps_spikes_and_xy_pairing():
    data = generate()
    data[131, 2] = 4.5
    data[501, 1] = -4.2
    session = RawSignalSession()
    result = session.load(data, None, 'imported', 'test')
    view = result['view']
    time = np.array(view['time_points'])
    assert np.max(time[:, 2]) == 4.5 and np.min(time[:, 1]) == -4.2
    assert len(time) <= 1602 and len(view['xy_points']) <= 12000
    assert np.all(np.diff(time[:, 0]) > 0)
    pairs = {tuple(row) for row in data[:10000, 1:]}
    assert all(tuple(point) in pairs for point in view['xy_points'])
    assert result['windows'] == [] and result['reference'] is None


def test_api_demo_import_export_and_stale_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as client:
        sign_in(client)
        catalog = client.get('/api/raw-signal/scenarios').json()
        assert len(catalog) == 16
        assert {'dual_trace', 'triple_trace', 'quad_trace'} <= {s['key'] for s in catalog}
        res = client.post('/api/raw-signal/demo', json={'case': 'baseline_down'})
        assert res.status_code == 200, res.text
        first = res.json()
        assert first['counts']['ALARM'] == 5 and first['source'] == 'synthetic'
        csv = client.post('/api/raw-signal/export', json={'session_id': first['session_id']}).json()['csv']
        np.testing.assert_allclose(read_csv(csv), generate('baseline_down'), rtol=1e-8, atol=1e-9)
        second = client.post('/api/raw-signal/csv', json={'csv': csv}).json()
        assert second['reference'] is None and second['windows'] == []
        assert client.post('/api/raw-signal/view', json={'session_id': first['session_id']}).status_code == 409
        # 导入只能使用显式正常参考，不能沿用此前仿真模型。
        with_ref = client.post('/api/raw-signal/csv', json={'csv': csv, 'reference_csv': write_csv(generate(seed=99))})
        assert with_ref.status_code == 200, with_ref.text
        assert with_ref.json()['reference']['source'] == 'imported'
        assert with_ref.json()['counts']['ALARM'] == 5
        last = with_ref.json()
        view = client.post('/api/raw-signal/view', json={'session_id': last['session_id'], 'start_s': 5.9, 'window_s': .5})
        assert view.status_code == 200
        assert view.json()['end_s'] == pytest.approx(6)
        assert client.post('/api/raw-signal/demo', json={'duration': 12, 'sample_rate': 40000}).status_code == 422
        assert client.post('/api/raw-signal/demo', json={'case': 'unknown'}).status_code == 422
        assert client.post('/api/raw-signal/csv', json={'csv': 'bad'}).status_code == 422
        assert client.post('/api/raw-signal/view', json={'session_id': last['session_id'], 'window_s': 0}).status_code == 422


def test_raw_api_keeps_packaged_session_protection(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('APP_SESSION_TOKEN', 'test-only-session')
    with TestClient(create_app()) as client:
        assert client.post('/api/raw-signal/demo', json={}).status_code == 401
        client.headers['x-session-token']='test-only-session'
        sign_in(client)
        assert client.get('/api/raw-signal/scenarios', headers={'x-session-token': 'test-only-session'}).status_code == 200
