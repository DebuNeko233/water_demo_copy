"""按 wave_collector 9036a22 的 exportCsv() 协议验证格式与连续性边界。"""
import numpy as np
import pytest
from fastapi.testclient import TestClient
from account_client import sign_in

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.collector_csv import read_signal_csv


def collector_text(unit='mV', rate=1250000, count=2000):
    lines = ['meta_key,meta_value,sample_index,X1,Y1,X2,Y2']
    for key, value in [('format', 'zhuru-wave-v1'), ('sample_rate_hz', str(rate)),
                       ('channel_count', '4'), ('channel_names', 'X1|Y1|X2|Y2'),
                       ('amplitude_unit', unit), ('synchronized', 'true'),
                       ('source', 'zwraw-v1'), ('original_start_index', '200000')]:
        lines.append(f'{key},{value},,,,,')
    scale = 1000 if unit == 'mV' else 1
    for i in range(count):
        lines.append(f',,{i},{scale*(i/count)},{scale*2},{scale*3},{scale*4}')
    return '\n'.join(lines) + '\n'


@pytest.mark.parametrize('unit', ['V', 'mV'])
def test_maps_physical_channels_and_converts_units(unit):
    data, meta = read_signal_csv('\ufeff' + collector_text(unit), 'Y2', 'X2')
    np.testing.assert_allclose(data[:, 1], 4)
    np.testing.assert_allclose(data[:, 2], 3)
    assert data[1, 0] == pytest.approx(1 / 1250000)
    assert meta['unit'] == 'V' and meta['input_unit'] == unit
    assert meta['original_start_index'] == 200000
    assert meta['continuity'] == 'unverified'


@pytest.mark.parametrize(('old', 'new'), [
    ('synchronized,true', 'synchronized,false'),
    ('sample_rate_hz,1250000', 'sample_rate_hz,0'),
    ('sample_rate_hz,1250000', 'sample_rate_hz,nan'),
    ('channel_count,4', 'channel_count,2'),
    ('amplitude_unit,mV', 'amplitude_unit,A'),
    ('\n,,100,', '\n,,99,'),
    ('\n,,100,', '\n,,101,'),
    ('channel_names,X1|Y1|X2|Y2', 'channel_names,X1|Y1|Y2|X2'),
])
def test_rejects_invalid_metadata_or_missing_samples(old, new):
    with pytest.raises(ValueError):
        read_signal_csv(collector_text().replace(old, new))


def test_rejects_same_channel_or_absent_channel():
    with pytest.raises(ValueError): read_signal_csv(collector_text(), 'X1', 'X1')
    with pytest.raises(ValueError): read_signal_csv(collector_text(), 'X3', 'Y1')


def test_short_collector_export_displays_without_claiming_continuous_normal(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    text = collector_text()
    with TestClient(create_app()) as client:
        sign_in(client)
        response = client.post('/api/raw-signal/csv', json={'csv': text, 'scan_channel': 'Y2', 'beam_channel': 'X2'})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['units'] == {'scan': 'V', 'beam': 'V'}
        assert result['sample_rate'] == pytest.approx(1250000)
        assert result['duration_s'] == pytest.approx(.0016)
        assert result['windows'] == [] and result['reference'] is None
        assert result['analysis_note'] and result['acquisition']['continuity'] == 'unverified'
        assert result['view']['xy_points'][0] == [4, 3]
        exported = client.post('/api/raw-signal/export', json={'session_id': result['session_id']}).json()['csv']
        assert exported == text  # 不在再导出时剥离采集元信息。
        again = client.post('/api/raw-signal/csv', json={'csv': exported}).json()
        assert again['reference'] is None and again['analysis_note']
