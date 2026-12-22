"""Large CSV uses the same approved source and detector, without giant JSON bodies."""
from dataclasses import asdict

import numpy as np
import pytest
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services import raw_signal_file
from zhuru_wave_backend.services.raw_signal_detection import write_csv
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.waveform_detection import WaveLayout


def test_longer_than_old_limit_import_snapshot_seek_restart(monkeypatch, tmp_path):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path/'app'))
    # The new file route must accept >240000 rows; the old text route stays bounded.
    data=np.column_stack((np.arange(300000)/10000, np.sin(np.arange(300000)/50), np.ones(300000)))
    path=tmp_path/'long.csv'
    np.savetxt(path,data,delimiter=',',header='time_s,scan,beam',comments='',fmt='%.10g')
    with TestClient(create_app()) as c:
        token=c.post('/api/users/setup',json={'password':'LongCsvTest123'}).json()['admin_token']
        req={'admin_token':token,'source':{'kind':'csv'},'csv_path':str(path)}
        assert c.post('/api/video/source/save',json={**req,'admin_token':'bad'}).status_code==403
        saved=c.post('/api/video/source/save',json=req)
        assert saved.status_code==200,saved.text
        assert saved.json()['source']['raw_id']
        assert str(path) not in str(c.get('/api/video/source').json())
        profile={'layout':asdict(WaveLayout(640,480,320,72,192,408,256,140,140))}
        assert c.post('/api/waveform/profile/save',json={'admin_token':token,'profile':profile}).status_code==200
        snap=c.post('/api/video/snapshot',json={'admin_token':token,'time_s':20})
        assert snap.status_code==200,snap.text
        assert snap.json()['duration_s']==pytest.approx(30)
        assert snap.json()['time_s']==20
        assert c.post('/api/video/source/save',json={**req,'csv_text':'anything'}).status_code==422
        assert c.post('/api/video/source/save',json={**req,'source':{'kind':'usb'}}).status_code==422
        # An invalid late row cannot replace the approved dataset.
        with path.open('a') as f:f.write('bad,row,here\n')
        assert c.post('/api/video/source/save',json=req).status_code==422
        assert c.post('/api/video/source/config',json={'admin_token':token}).json()['raw_id']==saved.json()['source']['raw_id']
    with TestClient(create_app()) as c:
        token=c.post('/api/users/login',json={'username':'admin', 'password':'LongCsvTest123'}).json()['admin_token']
        result=c.post('/api/waveform/open',json={'detecting':True}).json()
        assert result['duration_s']==pytest.approx(30)
        assert c.post('/api/video/seek',json={'session_id':result['session_id'],'time_s':29}).status_code==403
        packet=c.post('/api/video/seek',json={'admin_token':token,'session_id':result['session_id'],'time_s':29}).json()
        assert packet['time_s']==29 and packet['display']['batches']


def test_file_limits_header_validation_and_bad_timestamps(monkeypatch,tmp_path):
    path=tmp_path/'sample.csv'
    text=write_csv(generate(duration=1))
    path.write_text('\ufeff'+text,encoding='utf-8')
    assert raw_signal_file.read_signal_file(str(path))[0].shape==(20000,3)
    for name in ('relative.csv','https://example.com/test.csv',str(tmp_path/'missing.csv')):
        with pytest.raises(ValueError):raw_signal_file.read_signal_file(name)
    monkeypatch.setattr(raw_signal_file,'MAX_FILE_BYTES',100)
    with pytest.raises(ValueError,match='256 MB'):raw_signal_file.read_signal_file(str(path))
    monkeypatch.setattr(raw_signal_file,'MAX_FILE_BYTES',256000000)
    monkeypatch.setattr(raw_signal_file,'MAX_FILE_SAMPLES',10000)
    with pytest.raises(ValueError,match='10000'):raw_signal_file.read_signal_file(str(path))
    monkeypatch.setattr(raw_signal_file,'MAX_FILE_SAMPLES',6000000)
    for value in ('x'*4097+'\n',text.replace('time_s,scan,beam','time,scan,beam'),
                  text.replace('5e-05,','0,',1), text.replace('5e-05,','nan,',1)):
        path.write_text(value)
        with pytest.raises(ValueError):raw_signal_file.read_signal_file(str(path))
