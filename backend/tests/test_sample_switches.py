"""原始判定开关、配置升级与真实采样路径的隔离测试。"""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.sample_check.settings import CATALOG, HEIGHTS, SampleSettings
from zhuru_wave_backend.services.waveform_profile import WaveProfile, export_wave_profile, read_wave_profile
from test_sample_check import analyze


def test_registry_and_saved_switches(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    old = WaveProfile(version=5, settings={'raw_check': {'mode': 'observe', 'protrusion': 5}})
    cfg = old.settings.raw_check
    assert cfg.inner_shift == 15 and cfg.mode == 'observe'
    assert cfg.sections == HEIGHTS and set(cfg.check_modes) == set(CATALOG)
    assert cfg.decides('central_cross') and (cfg.central_cross, cfg.central_share) == (15, 20)
    assert {k for k, v in cfg.check_modes.items() if v == 'observe'} == {
        'scan_speed', 'inner_cross', 'dispersion', 'base_noise', 'timeout_s'
    }
    assert not cfg.enabled('top_shift')
    with TestClient(create_app()) as client:
        token = client.post('/api/users/setup', json={'password':'RawChecks-test-2026'}).json()['admin_token']
        defaults = client.get('/api/waveform/profile/defaults').json()
        assert [r['key'] for r in defaults['sample_rules']] == list(CATALOG)
        assert {r['key']: r['default'] for r in defaults['sample_rules']} == cfg.check_modes
        profile = client.get('/api/waveform/profile').json()
        raw = profile['settings']['raw_check']
        assert raw['check_modes']['scan_speed'] == 'observe' and raw['scan_speed'] == 15
        assert raw['check_modes']['timeout_s'] == 'observe' and raw['timeout_s'] == 5
        raw.update(sections=[70, 20, 40, 60], inner_cross=1.75, cross_share=25,
                   central_cross=18, central_share=23)
        raw['check_modes'].update(inner_cross='decide', central_cross='observe', notch='off',
                                  scan_speed='decide', timeout_s='decide')
        saved = client.post('/api/waveform/profile/save', json={'admin_token': token, 'profile':profile})
        assert saved.status_code == 200
    with TestClient(create_app()) as client:
        assert client.post('/api/users/login', json={'username':'admin', 'password':'RawChecks-test-2026'}).status_code == 200
        loaded = WaveProfile.model_validate(client.get('/api/waveform/profile').json())
    check = loaded.settings.raw_check
    assert check.sections == (20, 40, 60, 70) and set(check.core) <= set(check.sections)
    assert check.decides('inner_cross') and not check.enabled('notch')
    assert check.decides('scan_speed') and check.decides('timeout_s')
    assert check.cross_share == 25 and check.inner_cross == 1.75
    assert check.check_modes['central_cross'] == 'observe' and (check.central_cross, check.central_share) == (18, 23)
    path = tmp_path / 'profile.zip'
    export_wave_profile(loaded, path)
    assert read_wave_profile(path) == loaded


@pytest.mark.parametrize('bad', [
    {'check_modes': {'bad': 'off'}}, {'check_modes': {'dual': 'enabled'}},
    {'sections': [20, 55]}, {'sections': [25, 25, 50]}, {'sections': [25, 51, 75]},
    {'cross_share': 0}, {'base_noise': 101}, {'central_share': 0}, {'central_cross': 101},
])
def test_reject_invalid(bad):
    with pytest.raises(ValueError):
        WaveProfile(settings={'raw_check': bad})


def inner_waves(shift):
    # 外轨、半高中心和轨迹数量保持不变，只有内轨在不同高度交换左右顺序。
    i = np.arange(60000)
    x = 2.5 * (1 - 4 * np.abs((i % 100) / 100 - .5))
    y = np.empty_like(x)
    for j in range(600):
        chunk = slice(j*100, (j+1)*100)
        kind = j % 5
        foot, top = [(2, 1.55), (1.95, 1.50), (1.63, 1.01), (1.35, .65), (1.30, .60)][kind]
        a = 0 if j < 200 else [0, 0, 0, shift, -shift][kind]
        y[chunk] = np.interp(x[chunk], [-foot-a, -top+a, top+a, foot-a], [.2, 1.8, 1.8, .2])
    y += np.random.default_rng(53).normal(0, .002, len(y))
    return np.column_stack((i / 10000, x, y))


@pytest.mark.parametrize('sections', [(30, 50, 70), HEIGHTS[::2], HEIGHTS])
def test_internal_reversal(sections):
    data = inner_waves(.15)
    for mode in ('off', 'observe', 'decide'):
        rows = analyze(data, sections=sections, check_modes={'inner_cross': mode})
        assert rows[1]['status'] == 'OK'
        row = rows[4]
        assert row['status'] == ('NG' if mode == 'decide' else 'OK')
        if mode == 'off':
            assert 'inner_cross' not in row['checks'] and 'cross_levels' not in row
        else:
            assert row['checks']['inner_cross']['hit']
            assert max(row['cross_levels']) >= 1
    for waves, limit in [(inner_waves(0), 1.5), (data, 20)]:
        rows = analyze(waves, sections=sections, inner_cross=limit, check_modes={'inner_cross':'decide'})
        assert not any(r['hit'] for r in rows)


@pytest.mark.parametrize('key', ['dual', 'base_drop', 'top_shift', 'timeout_s','loss'])
def test_only_deciding_evidence_can_trigger(key):
    data = generate('normal', 2026, 6, 10000)
    part = data[30000:]
    if key == 'dual':
        part[:,1:] = generate('dual_trace', 2026, 3, 10000)[:,1:]
    if key == 'base_drop':
        part[:,2] -= .18
    if key == 'top_shift':
        part[:,2] = .2 + .60 * (part[:,2] - .2)
    if key in ('loss','timeout_s'):
        part[:,2] = .2 if key == 'timeout_s' else 1.1
    for mode in ('observe','off','decide'):
        row = analyze(data, check_modes={key:mode}, timeout_s=2)[-1]
        assert (row['status']=='NG') == (mode=='decide')
        if mode == 'off':
            assert key not in row.get('checks', {})
        else:
            assert row['checks'][key]['hit']


@pytest.mark.parametrize('mode', ['observe', 'off'])
def test_without_deciders_never_reports_ok(mode):
    rows = analyze(inner_waves(.15), check_modes=dict.fromkeys(CATALOG, mode))
    assert all(r['quality']=='no_rules' and r['status']=='UNKNOWN' for r in rows)


@pytest.mark.parametrize('key', CATALOG)
def test_every_switch_gates_evidence(key):
    for mode in ('off', 'observe', 'decide'):
        cfg = SampleSettings(check_modes={key: mode})
        row = {}
        assert cfg.report(row, key, getattr(cfg, key)*2) == (mode == 'decide')
        if mode == 'off':
            assert 'checks' not in row
        else:
            assert row['checks'][key] == dict(mode=mode, hit=True, level=2, title=CATALOG[key].title)


def test_observing_loss_never_turns_normal_waves_into_changeover():
    data = generate('normal', 2026, 6, 10000)
    data[30000:,2] = .2 + .6 * (data[30000:,2] - .2)
    rows = analyze(data, check_modes={'loss':'observe'}, loss=90)
    assert rows[3]['checks']['loss']['hit']  # 仅幅度切换时命中，后续参考随有效窗更新。
    assert not rows[4]['checks']['loss']['hit']
    assert all(r['status']=='OK' for r in rows[1:])


def test_disabled_crossing_and_high_limit_cannot_be_bypassed():
    data = generate('dual_trace', 2026, 5, 10000)
    assert analyze(data)[-1]['status'] == 'NG'
    assert analyze(data, dual=50)[-1]['status'] == 'OK'
    assert analyze(data, check_modes={'dual':'off'})[-1]['status'] == 'OK'
