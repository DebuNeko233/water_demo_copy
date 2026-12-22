"""导入采集端清单、物理通道映射和管理员手动覆盖。"""
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.collector_recording import HEADER
from zhuru_wave_backend.services.recording_metadata import inspect_recording
from zhuru_wave_backend.services.video_source import VideoSourceStore, open_capture


def recording(root, mask=7, names=('TTLB', 'Y', 'X', 'Y2'), **display):
    count = mask.bit_count()
    parts = []
    for i in range(2):
        name = f'part_{i+1:04}.zwraw'
        parts.append(dict(file=name, start_index=i*200, frames=200))
        points = np.tile([[0., .5, .25*i, 0], [.2, .9, .8, 0]], (100, 1))
        header = HEADER.pack(b'ZWRAW01\0', 1, mask, count, 1, 20000., i*200, 200, 0, bytes(8))
        (root/name).write_bytes(header+points[:, :count].astype('<f4').tobytes())
    path = root/'metadata.json'
    path.write_text(json.dumps(dict(format='zwraw-v1', channel_mask=mask, actual_rate_hz=20000,
                                    channel_names=names, segments=parts, display_unit='mV',
                                    canonical_unit='V')), encoding='utf-8-sig')
    if display:
        (root/'crt_display_settings.json').write_text(json.dumps(
            dict(format='nv6200a-crt-display-v1', **display)), encoding='utf-8')
    return path


@pytest.mark.parametrize('mask,names,expected', [
    (7, ['TTLB', 'Y', 'X', 'Y2'], ('X2', 'Y1', 'X1')),
    (7, [' beam ', 'ttl', 'scan', 'Y2'], ('X2', 'X1', 'Y1')),
    (13, ['X', 'X', 'TTLB', 'Y'], ('X1', 'Y2', 'X2')),
    (13, ['X', 'TTLB', 'Y'], ('X1', 'Y2', 'X2')),
])
def test_physical_roles_without_display(tmp_path, mask, names, expected):
    path = recording(tmp_path, mask, names)
    selected, info = inspect_recording(path)
    assert info['part'] == '*' and len(info['parts']) == 2 and info['duration_s'] == .02
    assert info['mapping'] == dict(zip(('scan_channel', 'beam_channel', 'ttlb_channel'), expected))
    assert inspect_recording(selected)[1]['mapping'] == info['mapping']
    path.unlink()
    isolated = inspect_recording(selected)[1]
    assert isolated['mapping'] is None and not isolated['parts']
    assert isolated['part'] == selected.name and isolated['duration_s'] == .01
    with pytest.raises(ValueError, match='metadata.json'):
        inspect_recording(selected, '*')


@pytest.mark.parametrize('mask,ttl', [(3, ''), (7, 'X2')])
def test_default_labels_use_crt_and_ignore_unrecorded_ttl(tmp_path, mask, ttl):
    path = recording(tmp_path, mask, ['X1', 'Y1', 'X2', 'Y2'], xChannel=0, yChannel=1,
                     ttlChannel=2, ttlMode='active_low', ttlThresholdV=.2)
    assert inspect_recording(path)[1]['mapping'] == dict(scan_channel='X1', beam_channel='Y1',
                                                        ttlb_channel=ttl)


@pytest.mark.parametrize('display', [dict(xChannel=0), dict(xChannel=3),
                                     dict(ttlThresholdV=1), dict(ttlDelaySamples=2)])
def test_conflicting_roles_or_gate_require_manual_selection(tmp_path, display):
    path = recording(tmp_path, **display)
    with pytest.raises(ValueError):
        inspect_recording(path)
    assert inspect_recording(path, manual=True)[1]['mapping'] is None


def test_reject_foreign_segment_or_inconsistent_header(tmp_path):
    path = recording(tmp_path)
    with pytest.raises(ValueError):
        inspect_recording(path, '../part_0001.zwraw')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    data['segments'][0]['frames'] += 1
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        inspect_recording(path, manual=True)
    data['segments'][0]['file'] = '../part_0001.zwraw'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        inspect_recording(path)
    assert inspect_recording(tmp_path/'part_0001.zwraw', manual=True)[1]['mapping'] is None


def test_preview_save_replay_override_and_failed_import(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    path = recording(tmp_path, xChannel=2, yChannel=1, ttlChannel=0, ttlMode='active_low',
                     centerXV=.5, centerYV=.5, pixelsPerVX=640, pixelsPerVY=480,
                     rasterWidth=640, rasterHeight=480)
    with TestClient(create_app()) as c:
        token = c.post('/api/users/setup', json={'password': 'Metadata123'}).json()['admin_token']
        preview, save = '/api/video/source/recording-info', '/api/video/source/save'
        request = dict(path=str(path), part='part_0002.zwraw')
        assert c.post(preview, json=dict(admin_token='wrong', **request)).status_code == 403
        info = c.post(preview, json=dict(admin_token=token, **request)).json()
        assert info['part'] == request['part'] and info['duration_s'] == .01
        assert info['ranges'] == dict(scan_min=0, scan_max=1, beam_min=0, beam_max=1)
        assert VideoSourceStore().current().kind == 'csv'
        body = dict(admin_token=token, csv_path=str(path), recording_part=request['part'],
                    source=dict(kind='csv'))
        saved = c.post(save, json=body).json()['source']
        assert all(saved[k] == v for k, v in info['mapping'].items())
        cap = open_capture(VideoSourceStore().current())
        try:
            ok, image = cap.read()
            # 第二段中低电平点 (0.25, 0.5) 可见，等于阈值的点被消隐。
            assert ok and image[240, 172, 1] and np.count_nonzero(image) == 9
        finally:
            cap.release()
        body.update(manual_channels=True, source=dict(kind='csv', scan_channel='Y1',
                                                      beam_channel='X2', ttlb_channel=''))
        result = c.post(save, json=body).json()
        assert result['reference_invalidated'] and result['source']['scan_channel'] == 'Y1'
        assert result['source']['ttlb_channel'] == ''
        (tmp_path/request['part']).unlink()
        assert c.post(save, json=body).status_code == 422
        assert VideoSourceStore().current().raw_id == result['source']['raw_id']
        assert len(list((tmp_path/'video'/'raw').glob('*.zwraw'))) == 1
