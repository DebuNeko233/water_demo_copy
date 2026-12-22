import json
import zipfile
import pytest
from dataclasses import asdict, replace

from zhuru_wave_backend.services.waveform_detection import WaveSettings

from zhuru_wave_backend.services.waveform_profile import (
    WaveProfile, WaveProfileStore, export_wave_profile, read_wave_profile,
)


def legacy_profile():
    return {
        'version': 1,
        'layout': {'width': 240, 'height': 180, 'center_x': 120,
                   'top_y': 10, 'split_y': 60, 'bottom_y': 170,
                   'outer_half_width': 100, 'inner_half_width': 55, 'top_half_width': 45},
        'settings': {'entropy_ranges': [[i/10, (i+1)/10] for i in range(6)],
                     'symmetry_min': [.71, .82, .93]},
    }


def assert_migrated(profile, old):
    assert profile.version == 5
    assert {k:v for k,v in profile.model_dump()['layout'].items() if k != 'baseline'} == old['layout']
    assert profile.layout.baseline is None
    assert list(profile.settings.entropy_ranges) == [
        tuple(old['settings']['entropy_ranges'][i]) for i in (0, 1, 4, 5, 2, 3)
    ]
    assert profile.settings.symmetry_min == (.71, .93, .82)
    assert profile.settings.role_detection


def test_old_profile_preserves_physical_thresholds_and_does_not_swap_twice(tmp_path):
    old = legacy_profile()
    path = tmp_path / 'profile.json'
    path.write_text(json.dumps(old), encoding='utf-8')
    store = WaveProfileStore(path)
    assert_migrated(store.current(), old)
    saved = store.save(store.current())
    assert_migrated(saved, old)
    assert json.loads(path.read_text(encoding='utf-8'))['version'] == 5
    assert_migrated(WaveProfileStore(path).current(), old)


def test_legacy_archive_migrates_and_new_archive_keeps_numbering(tmp_path):
    old = legacy_profile()
    source = tmp_path / 'old.zip'
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('waveform-profile-v1.json', json.dumps(old))
    profile = read_wave_profile(source)
    assert_migrated(profile, old)
    target = tmp_path / 'new.zip'
    export_wave_profile(profile, target)
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ['waveform-profile-v5.json']
    assert_migrated(read_wave_profile(target), old)


def test_empty_reference_stays_empty():
    p = WaveProfile.model_validate({'version': 1, 'settings': {'entropy_ranges': []}})
    assert p.version == 5
    assert p.settings.entropy_ranges == ()


def test_v3_reference_migrates_without_changing_its_physical_bounds(tmp_path):
    raw = {'version': 3, 'settings': {'role_detection': True,
           'role_reference': [[(1., 8.)]*16 for _ in range(4)]}}
    source = tmp_path/'v3.zip'
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('waveform-profile-v3.json', json.dumps(raw))
    profile = read_wave_profile(source)
    assert profile.version == 5
    assert profile.settings.role_reference == tuple(tuple((1.,8.) for _ in range(16)) for _ in range(4))
    # v4 允许顶框长期空白的位置没有参考；往返存储不能把 null 变成 0 高度。
    raw['version'] = 4
    raw['settings']['role_reference'][2][:3] = [None]*3
    current = WaveProfile.model_validate(raw)
    export_wave_profile(current, tmp_path/'v4.zip')
    assert read_wave_profile(tmp_path/'v4.zip') == current


@pytest.mark.parametrize('version', [1, 2, 3, 4])
def test_legacy_algorithm_migrates_once_at_startup_without_changing_layout(tmp_path, version):
    raw = legacy_profile()
    raw['version'] = version
    raw['settings'].update(role_detection=False, expansion_min_pixels=24,
                           side_error_px=4., top_error_px=8., hue_min=40,
                           ng_hold_s=.7, recover_hold_s=.8)
    path = tmp_path/'profile.json'
    path.write_text(json.dumps(raw))
    store = WaveProfileStore(path)
    p = store.current()
    assert p.settings.role_detection and not p.settings.role_reference
    assert p.settings.raw_check.mode == "decide"
    assert (p.settings.expansion_min_pixels,p.settings.side_error_px,p.settings.top_error_px) == (96,1.5,4.)
    assert (p.settings.hue_min,p.settings.ng_hold_s,p.settings.recover_hold_s) == (40,.7,.8)
    assert {k:v for k,v in asdict(p.layout).items() if k!='baseline'} == raw['layout']
    assert json.loads(path.read_text())['settings']['role_detection'] is True
    stamp = path.stat().st_mtime_ns
    assert WaveProfileStore(path).current() == p
    assert path.stat().st_mtime_ns == stamp


def test_current_reference_and_custom_role_thresholds_survive_restart(tmp_path):
    p = WaveProfile(settings=WaveSettings(role_reference=tuple(((2.,5.),)*16 for _ in range(4)),
                    expansion_min_pixels=150, side_error_px=2.5, top_error_px=6.))
    path = tmp_path/'profile.json'
    WaveProfileStore(path).save(p)
    assert WaveProfileStore(path).current() == p
    # 应用保存入口不能通过传入旧 dataclass 重新启用熵判定。
    migrated = WaveProfile(settings=replace(p.settings, role_detection=False))
    assert migrated.settings.role_detection and not migrated.settings.role_reference


def test_new_settings_use_calibrated_role_defaults_without_a_preset_click():
    for cfg in (WaveSettings(), WaveProfile().settings, WaveProfile(settings={}).settings):
        assert cfg.role_detection
        assert (cfg.expansion_min_pixels,cfg.side_error_px,cfg.top_error_px) == (96,1.5,4.)
        assert (cfg.ng_hold_s,cfg.recover_hold_s) == (.2,.32)
        assert not cfg.role_reference  # 未确认过的数据不能自动当正常参考。


@pytest.mark.parametrize('previous', ['observe', 'off', 'decide'])
def test_v4_upgrades_once_and_preserves_custom_detector_parameters(tmp_path, previous):
    raw = legacy_profile()
    raw['version'] = 4
    raw['settings'] = {
        'raw_check': {'mode': previous, 'timeout_s': 9, 'base_drop': 11.5},
        'role_reference': [[(1., 8.)]*16 for _ in range(4)],
        'algorithm_modes': {'expansion': 'off', 'contour': 'decide'},
    }
    path = tmp_path/'profile.json'
    path.write_text(json.dumps(raw))
    store = WaveProfileStore(path)
    profile = store.current()
    assert profile.version == 5
    assert profile.settings.raw_check.mode == 'decide'
    assert profile.settings.raw_check.timeout_s == 9 and profile.settings.raw_check.base_drop == 11.5
    assert profile.settings.role_reference[2][2] == (1., 8.)
    assert profile.settings.algorithm_modes == raw['settings']['algorithm_modes']
    assert profile.layout.center_x == 120
    old_archive = tmp_path/'old.zip'
    with zipfile.ZipFile(old_archive, 'w') as z:
        z.writestr('waveform-profile-v4.json', json.dumps(raw))
    assert read_wave_profile(old_archive) == profile
    assert json.loads(path.read_text())['settings']['raw_check']['mode'] == 'decide'
    saved = profile.model_dump(mode='json')
    saved['settings']['raw_check']['mode'] = previous
    store.save(WaveProfile.model_validate(saved))
    assert WaveProfileStore(path).current().settings.raw_check.mode == previous
