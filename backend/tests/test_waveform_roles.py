from dataclasses import replace

import cv2
import numpy as np
import pytest

from zhuru_wave_backend.services.waveform_detection import WaveformDetector, WaveSettings, WaveLayout, BaselineROI
from zhuru_wave_backend.services.waveform_roles import learn_role_reference


LAYOUT = WaveLayout(640, 480, 320, 72, 192, 408, 256, 196, 140,
                    BaselineROI(64, 389, 512, 32))


def frame():
    f = np.zeros((480, 640, 3), np.uint8)
    points = np.array([[73, 384], [128, 384], [178, 104], [462, 104], [512, 384], [567, 384]])
    cv2.polylines(f, [points], False, (0, 255, 0), 2)
    cv2.line(f, (73, 384), (567, 384), (0, 255, 0), 2)
    return f


def settings(f):
    r = WaveformDetector(LAYOUT, WaveSettings(role_detection=True)).process(f, 0)
    return WaveSettings(role_detection=True, role_reference=learn_role_reference([r['role_features']]),
                        expansion_min_pixels=24, side_error_px=4, top_error_px=4,
                        ng_hold_s=.2, recover_hold_s=.32)


def test_empty_expansion_rois_are_normal_and_symmetric_expansion_is_abnormal():
    f = frame()
    cfg = settings(f)
    d = WaveformDetector(LAYOUT, cfg)
    first = d.process(f, 0)
    assert first['role_scores'][:2] == [0, 0]
    assert not first['invalid_regions']
    assert d.process(f, .32)['status'] == 'OK'
    # 双向均匀变宽仍然左右对称；1/2 不依赖不对称或熵变化。
    wide = cv2.warpAffine(f, np.array([[1.15, 0, -48], [0, 1, 0]], dtype=float), (640, 480))
    r = d.process(wide, .36)
    assert {1, 2} <= set(r['bad_regions'])
    assert not r['bad_pairs']
    assert d.process(wide, .56)['status'] == 'NG'


@pytest.mark.parametrize('region', [3, 4, 5, 6])
def test_each_contour_region_is_detected_independently(region):
    f = frame()
    cfg = settings(f)
    altered = f.copy()
    x0, y0, x1, y1 = LAYOUT.rectangles()[region]
    if region in (3, 4):
        part = altered[240:320, x0:x1].copy()
        altered[240:320, x0:x1] = np.roll(part, 12 if region == 3 else -12, axis=1)
    else:
        part = altered[y0:y1, x0:x1].copy()
        altered[y0:y1, x0:x1] = np.roll(part, 15, axis=0)
    r = WaveformDetector(LAYOUT, cfg).process(altered, 0)
    assert r['bad_regions'] == [region]


def test_local_loss_is_ng_but_complete_loss_is_unknown_and_baseline_still_wins():
    f = frame()
    cfg = replace(settings(f), ng_hold_s=0)
    local = f.copy()
    x0, y0, x1, y1 = LAYOUT.rectangles()[6]
    local[y0:y1, x0:x1] = 0
    r = WaveformDetector(LAYOUT, cfg).process(local, 0)
    assert r['status'] == 'NG' and 6 in r['bad_regions'] and 6 in r['invalid_regions']
    lost = np.zeros_like(f)
    cv2.line(lost, (73, 384), (567, 384), (0, 255, 0), 2)
    r = WaveformDetector(LAYOUT, cfg).process(lost, 0)
    assert r['status'] == 'UNKNOWN' and r['reason'] == 'INVALID_TRACE'
    cv2.line(lost, (73, 398), (567, 398), (0, 255, 0), 2)
    r = WaveformDetector(LAYOUT, cfg).process(lost, 0)
    assert r['status'] == 'NG' and r['baseline_bad']


def test_temporal_confirmation_recovery_and_seek_reset():
    f = frame()
    bad = cv2.warpAffine(f, np.array([[1.15, 0, -48], [0, 1, 0]], dtype=float), (640, 480))
    d = WaveformDetector(LAYOUT, settings(f))
    d.process(f, 0)
    assert d.process(f, .32)['status'] == 'OK'
    assert d.process(bad, .36)['status'] == 'WARMUP'
    assert d.process(f, .40)['status'] != 'NG'
    assert d.process(f, .72)['status'] == 'OK'
    d.process(bad, .76)
    assert d.process(bad, .96)['status'] == 'NG'
    assert d.process(f, 1.0)['status'] == 'NG'
    assert d.process(f, 1.32)['status'] == 'OK'
    d.reset()
    assert d.process(f, 0)['status'] == 'WARMUP'


def test_reference_validation_and_new_factory_profile():
    from zhuru_wave_backend.services.waveform_profile import WaveProfile
    assert WaveProfile().settings.role_detection
    with pytest.raises(ValueError):
        WaveSettings(role_reference=(((0., 1.),),)*4)
    with pytest.raises(ValueError):
        WaveSettings(top_error_px=float('nan'))


def test_thin_top_strip_accepts_permanent_blank_margins_and_detects_local_loss():
    layout = WaveLayout(640, 480, 320, 86, 107, 362, 262, 186, 168,
                        BaselineROI(62, 388, 512, 21))
    # 窄条布局的正常轮廓应位于扩展保护带内侧。
    f = cv2.warpAffine(frame(), np.array([[.9, 0, 32], [0, 1, 0]], dtype=float), (640, 480))
    first = WaveformDetector(layout, WaveSettings(role_detection=True)).process(f, 0)
    reference = learn_role_reference([first['role_features']])
    assert any(v is None for v in reference[2])
    assert any(v is None for v in reference[3])
    cfg = WaveSettings(role_detection=True, role_reference=reference, ng_hold_s=0)
    detector = WaveformDetector(layout, cfg)
    assert not detector.process(f, 0)['bad_regions']
    assert detector.process(f, 1)['status'] == 'WARMUP'  # 长间隔重置。
    assert detector.process(f, 1.5)['status'] == 'OK'
    f[86:107, 320:488] = 0
    result = detector.process(f, 1.54)
    assert result['status'] == 'NG' and result['bad_regions'] == [6]


def test_side_boxes_above_baseline_do_not_discard_their_visible_bottom():
    from zhuru_wave_backend.services.waveform_roles import role_features
    layout = WaveLayout(640, 480, 320, 86, 107, 362, 262, 186, 168,
                        BaselineROI(62, 388, 512, 21))
    f = frame()
    # 异常仅在侧框最底部，旧的固定 15% 排除会将它隐藏。
    cv2.line(f, (85, 345), (85, 359), (0, 255, 0), 2)
    r = WaveformDetector(layout, WaveSettings(role_detection=True)).process(f, 0)
    assert r['role_features']['expansion_pixels'][0] > 24
    # 旧版直接特征接口保持原排除规则，用于已有配置及复现。
    masks = {n: f[y0:y1, x0:x1, 1] > 0 for n, (x0,y0,x1,y1) in layout.rectangles().items()}
    assert role_features(masks)['expansion_pixels'][0] == 0


def test_reference_rejects_almost_empty_or_nonfinite_bounds():
    with pytest.raises(ValueError):
        WaveSettings(role_reference=((None,)*16,)*4)
    with pytest.raises(ValueError):
        WaveSettings(role_reference=(((0., float('nan')),)*16,)*4)
