"""自动标定不改变用户已保存的扩展边界、区域7或正常参考。"""
from dataclasses import replace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.collector_recording import HEADER, CollectorRecording
from zhuru_wave_backend.services.waveform_alignment import suggest_calibration
from zhuru_wave_backend.services.waveform_detection import (
    WaveSettings, WaveformDetector, extract_trace, render_waveform_frame,
)
from zhuru_wave_backend.services.waveform_profile import WaveProfile, WaveProfileStore
from zhuru_wave_backend.services.waveform_roles import learn_role_reference


def frame(top=104, base=384, extra_width=0, notch=0):
    image = np.zeros((480, 640, 3), np.uint8)
    green = (0, 255, 0)
    points = np.array([(128-extra_width, base), (178-extra_width, top),
                       (280, top), (320, top+notch), (360, top),
                       (462+extra_width, top), (512+extra_width, base)])
    cv2.polylines(image, [points], False, green, 2)
    cv2.line(image, (73, base), (567, base), green, 2)
    return image


def auto_detector():
    image = frame()
    proposal = suggest_calibration(extract_trace(image, WaveSettings()))
    profile = WaveProfile(layout=proposal['layout'], settings={
        'height_anchor': proposal['height_anchor'], 'ng_hold_s': 0, 'recover_hold_s': 0})
    r = WaveformDetector(profile.layout, profile.settings).process(image, 0)
    assert r['reason'] == 'REFERENCE_REQUIRED' and not r['baseline_bad']
    reference = learn_role_reference([r['role_features']])
    return WaveformDetector(profile.layout, replace(profile.settings, role_reference=reference))


def test_tracking_and_preview_keep_fixed_horizontal_and_baseline_guard():
    d = auto_detector()
    layout = d.layout
    assert layout.center_x == 320 and layout.baseline.y > 385
    assert d.process(frame(), 0)['status'] == 'OK'
    low = frame(top=215)
    result = d.process(low, .04)
    assert result['status'] == 'OK'
    assert result['tracked_bounds'] == [214, 385]
    assert result['active_rows'][0] == layout.top_y + 111
    assert d.layout == layout
    painted = render_waveform_frame(low, layout, result)
    assert painted[result['active_rows'][0], 320].any()
    assert not painted[layout.top_y, 320].any()
    assert not low[result['active_rows'][0], 320].any()
    assert {1, 2} <= set(d.process(frame(extra_width=28), .08)['bad_regions'])
    down = d.process(frame(top=150, base=430), .12)
    assert down['baseline_bad'] and 7 in down['bad_regions'] and down['status'] == 'NG'


def test_quantized_baseline_in_collector_display_range():
    mask = extract_trace(frame(), WaveSettings()).astype(bool)
    # 右侧有一部分列的下沿只落在相邻电压档，区域7仍须避开两档。
    mask[:, 532:] = np.roll(mask[:, 532:], -12, axis=0)
    proposal = suggest_calibration(mask)
    assert proposal['layout']['baseline']['y'] > 385
    mask[:, 532:] = np.roll(mask[:, 532:], -20, axis=0)
    assert suggest_calibration(mask) is None


def test_notch_survives_tracking_and_no_learning_on_missing_trace():
    d = auto_detector()
    result = d.process(frame(notch=45), 0)
    assert result['status'] == 'NG' and set(result['bad_regions']) & {5, 6}
    for i, bad in enumerate([np.zeros_like(frame()), frame(top=382), frame(top=330)], 1):
        result = d.process(bad, i*.04)
        assert result['status'] == 'UNKNOWN' and result['reason'] == 'HEIGHT_UNAVAILABLE'
        assert result['role_features'] is None and result['active_rows'] is None
    assert d.process(frame(), .2)['status'] == 'OK'


@pytest.mark.parametrize('mask', [np.zeros((480, 640), bool), np.ones((64, 64), bool),
                                  np.eye(160, dtype=bool), np.ones((16, 10), bool)])
def test_unreliable_picture_never_proposes_layout(mask):
    assert suggest_calibration(mask) is None


def test_snapshot_proposal_requires_confirmation_and_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        token = c.post('/api/users/setup', json={'password': 'AutoWave123'}).json()['admin_token']
        auth = {'admin_token': token}
        assert c.post('/api/video/source/save', json={**auth, 'source': {'kind': 'demo'}}).is_success
        proposal = c.post('/api/video/snapshot', json=auth).json()['auto_calibration']
        assert c.get('/api/waveform/profile').json()['layout'] is None
        profile = {'layout': proposal['layout'], 'settings': {'height_anchor': proposal['height_anchor']}}
        assert c.post('/api/waveform/profile/save', json={**auth, 'profile': profile}).is_success
        assert WaveProfileStore().current().settings.height_anchor == tuple(proposal['height_anchor'])
        preview = c.post('/api/waveform/open', json={**auth, 'detecting': False}).json()['frame']['result']
        assert preview['status'] == 'PAUSED' and preview['active_rows']
        session = c.post('/api/waveform/open', json={'detecting': True}).json()
        snapshot = c.post('/api/video/snapshot', json=auth).json()
        assert snapshot['auto_calibration']['tracked_layout'] == preview['active_layout']
        for field in ('active_center_x', 'active_rows', 'active_layout'):
            assert session['frame']['result'][field] == preview[field]
        assert session['frame']['result']['tracked_bounds'] == proposal['height_anchor']
        profile['settings']['height_anchor'] = [100, 600]
        assert c.post('/api/waveform/profile/save', json={**auth, 'profile': profile}).status_code == 422
        assert c.get('/api/waveform/profile').json()['settings']['height_anchor'] == proposal['height_anchor']


def test_zwraw_gate_precedes_auto_calibration(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    # CH1 消隐，CH2 为 BEAM，CH3 为 SCAN。刚好等于阈值的干扰点应被排除。
    y, x = np.where(frame()[:, :, 1] > 0)
    data = np.column_stack([np.zeros(len(x)), (456-y)/432, (x-24)/592])
    noise = np.column_stack([np.full(len(x), .2), np.full(len(x), .99), (x-24)/592])
    data = np.vstack([data, noise]).astype('<f4')
    path = tmp_path/'a.zwraw'
    path.write_bytes(HEADER.pack(b'ZWRAW01\0', 1, 7, 3, 1, len(data)*4., 0, len(data),
                                 0, bytes(8)) + data.tobytes())
    for ttlb in ['X2', 'Y1', 'Y2']:
        with pytest.raises(ValueError):
            CollectorRecording(path, 'X2', 'Y1', ttlb)
    with TestClient(create_app()) as c:
        token = c.post('/api/users/setup', json={'password': 'GateWave123'}).json()['admin_token']
        auth = {'admin_token': token}
        source = dict(kind='csv', scan_channel='X2', beam_channel='Y1', ttlb_channel='X1',
                      scan_min=0, scan_max=1, beam_min=0, beam_max=1)
        saved = c.post('/api/video/source/save', json={**auth, 'source': source,
                                                       'csv_path': str(path)}).json()['source']
        snap = c.post('/api/video/snapshot', json=auth).json()
        # frame() 的平台中心在 104 行，门控排除上方干扰点后以中线对框。
        assert snap['auto_calibration']['height_anchor'] == [104, 386]
        band = snap['auto_calibration']['layout']
        assert band['top_y'] + band['split_y'] == 2 * 104
        saved['ttlb_channel'] = ''
        changed = c.post('/api/video/source/save', json={**auth, 'source': saved}).json()
        assert changed['reference_invalidated']
        snap = c.post('/api/video/snapshot', json=auth).json()
        assert snap['auto_calibration']['height_anchor'][0] < 40


@pytest.mark.parametrize('offset', [-31, 42])
def test_large_shift_keeps_guards_and_reports_expansion(offset):
    detector = auto_detector()
    saved = detector.layout
    moved = np.roll(frame(top=180), offset, axis=1)
    r = detector.process(moved, 0)
    assert r['status'] == 'NG'
    guard = 1 if offset < 0 else 2
    assert guard in r['bad_regions']
    assert r['active_center_x'] == saved.center_x
    assert r['active_layout']['split_y'] == saved.split_y + 76
    mask = extract_trace(moved, detector.settings)
    for n in (1, 2, 3, 4):
        x0, _, x1, y1 = saved.rectangles()[n]
        y0 = r['active_layout']['split_y']
        assert r['pixel_counts'][n-1] == mask[y0:y1, x0:x1].sum()
    assert r['active_rows'][0] == saved.top_y + 76
    painted = render_waveform_frame(moved, saved, r)
    assert painted[r['active_rows'][0], r['active_center_x'] + saved.top_half_width - 1].any()
    expanded = np.roll(frame(extra_width=30), offset, axis=1)
    assert guard in detector.process(expanded, .04)['bad_regions']
    dropped = np.roll(frame(base=428), offset, axis=1)
    assert detector.process(dropped, .08)['baseline_bad']
    assert detector.layout == saved
    assert detector.process(frame(), .12)['active_center_x'] == saved.center_x


def test_partial_shift_jitter_and_missing_trace_do_not_recenter():
    detector = auto_detector()
    x = detector.layout.center_x
    jitter = detector.process(np.roll(frame(top=106), 2, axis=1), 0)
    assert jitter['active_center_x'] == x and jitter['active_rows'][0] == detector.layout.top_y
    # 两个基线端点偏移而波形主体没变。
    partial = frame()
    partial[382:] = np.roll(partial[382:], 43, axis=1)
    assert detector.process(partial, .04)['active_center_x'] == x
    assert detector.process(frame(top=382), .08)['active_center_x'] is None
    fixed = WaveformDetector(detector.layout, replace(detector.settings, height_anchor=None))
    r = fixed.process(np.roll(frame(), 32, axis=1), 0)
    assert r['active_center_x'] is None and r['active_rows'] is None


def test_manual_center_offset_survives_auto_follow():
    detector = auto_detector()
    layout = replace(detector.layout, center_x=332)
    adjusted = WaveformDetector(layout, replace(detector.settings, center_anchor=320))
    assert adjusted.process(frame(), 0)['active_center_x'] == 332
    assert adjusted.process(np.roll(frame(), -25, axis=1), .04)['active_center_x'] == 332
    with pytest.raises(ValueError):
        WaveProfile(layout=layout, settings=replace(adjusted.settings, center_anchor=640))


@pytest.mark.parametrize('top', [60, 180, 215])
def test_linked_side_masks_follow_top_without_changing_relative_shape(top):
    detector = auto_detector()
    image = frame(top=top)
    result = detector.process(image, 0)
    assert result['status'] == 'OK'
    mask = extract_trace(image, detector.settings)
    for n in (1, 2, 3, 4):
        x0, _, x1, y1 = detector.layout.rectangles()[n]
        y0 = result['active_layout']['split_y']
        assert result['pixel_counts'][n-1] == mask[y0:y1, x0:x1].sum()
    assert result['active_layout']['split_y'] == detector.layout.split_y + top - 104
    assert result['active_rows'][0] == detector.layout.top_y + top - 104


def test_start_without_saved_layout_is_session_only_and_respects_modes(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        token = c.post('/api/users/setup', json={'password': 'AutoWave123'}).json()['admin_token']
        auth = {'admin_token': token}
        assert c.post('/api/video/source/save', json={**auth, 'source': {'kind': 'demo'}}).is_success
        proposal = c.post('/api/video/snapshot', json=auth).json()['auto_calibration']
        original = c.get('/api/waveform/profile').json()
        opened = c.post('/api/waveform/open', json={'detecting': True})
        assert opened.is_success
        assert opened.json()['frame']['result']['active_layout'] == proposal['layout']
        assert c.get('/api/waveform/profile').json() == original
        for cfg in ({'track_points': False}, {'raw_check': {'mode': 'observe'}}, {'raw_check': {'mode': 'off'}}):
            assert c.post('/api/waveform/profile/save', json={**auth, 'profile': {'settings': cfg}}).is_success
            assert c.post('/api/waveform/open', json={'detecting': True}).status_code == 422
