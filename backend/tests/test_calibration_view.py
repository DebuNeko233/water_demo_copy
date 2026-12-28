"""标定必须在旧视野之外仍能读到完整的门控后波形。"""
import time
from base64 import b64decode

import numpy as np
from fastapi.testclient import TestClient

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.acquisition import Chunk
from zhuru_wave_backend.services.calibration_view import calibration_snapshot
from zhuru_wave_backend.services.live_wave_capture import LiveWaveCapture
from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.waveform_profile import WaveProfile


def samples(display):
    paths = (b64decode(p) for batch in display['batches'] for p in batch['paths'] if p)
    return np.concatenate([np.frombuffer(p, dtype='<f4', count=len(p)//9*2).reshape(-1, 2) for p in paths])


def test_expand_refresh_save_and_reopen(monkeypatch, tmp_path):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        token = c.post('/api/users/setup', json={'password': 'AutoWave123'}).json()['admin_token']

        def post(route, **data):
            r = c.post('/api/'+route, json=dict(admin_token=token, **data))
            assert r.status_code == 200, r.text[:250]
            return r.json()

        source = dict(kind='demo', scan_min=-1, scan_max=1, beam_min=.3, beam_max=1.)
        post('video/source/save', source=source)
        shot = post('video/snapshot')
        assert shot['original_bounds'] == [-1, 1, .3, 1.]
        bounds = shot['display']['bounds']
        x, y = samples(shot['display']).T
        assert bounds[0] < x.min() < -1 and 1 < x.max() < bounds[1]
        assert bounds[2] < y.min() < .3 and 1 < y.max() < bounds[3]
        assert post('video/snapshot', previous_bounds=bounds)['display']['bounds'] == bounds
        assert c.post('/api/video/snapshot', json=dict(admin_token=token, previous_bounds=[2,1,0,1])).status_code == 422
        assert c.app.state.waveform_profile.current().calibration_bounds is None
        fit = shot['auto_calibration']
        post('waveform/profile/save', profile=dict(layout=fit['layout'], calibration_bounds=bounds,
                                                  settings=dict(height_anchor=fit['height_anchor'])))
        assert post('video/snapshot')['original_bounds'] == bounds
        for detecting in (False, True):
            frame = post('waveform/open', detecting=detecting)['frame']
            assert frame['display']['bounds'] == bounds
            assert frame['result']['active_layout']['split_y'] == fit['layout']['split_y']
        assert c.app.state.video_source.current().beam_max == 1
        post('video/source/save', source=dict(source, raw_window_s=.8))
        assert post('video/snapshot')['original_bounds'] == bounds
        post('video/source/save', source=dict(source, beam_max=3.))
        assert post('video/snapshot')['original_bounds'] == [-1, 1, .3, 3.]


def test_triggered_snapshot_uses_display_window_and_never_crosses_a_gap():
    src = VideoSourceSettings(kind='hantek', scan_channel='X2', beam_channel='X1', ttlb_channel='Y1',
                              scan_min=-1, scan_max=1, beam_min=.3, beam_max=1., capture_window_ms=250)
    cap = LiveWaveCapture(src, start=False)
    cap.trace_enabled = False
    clock = time.monotonic()
    data = generate('normal', 42, 2, 40000)

    def accept(i):
        n = 8192
        _, x, y = data[i*n:(i+1)*n].T
        channels = {'X1': y, 'X2': x, 'Y1': np.zeros(len(x))}
        values = np.column_stack([channels[k] for k in cap.window.channels]).astype('<f4')
        values[0] = 99
        values[0, cap.window.ttlb_column] = .2
        if i == 0:
            values[1:10, cap.window.columns[0]] = -4
        cap.accept(Chunk(i, i*n, 1250000, values, i*20, clock+i*.02), cap.reader.stats())

    try:
        for i in range(8):
            accept(i)
        density = cap.pipeline.density.copy()
        _, display = calibration_snapshot(cap, WaveProfile())
        assert display['bounds'][0] < -4 and max(display['bounds']) < 10
        assert samples(display)[:, 0].min() == -4
        np.testing.assert_array_equal(cap.pipeline.density, density)
        assert len(cap.window.samples) == 8192
        accept(9)
        _, display = calibration_snapshot(cap, WaveProfile())
        assert display['bounds'][0] > -4
    finally:
        cap.release()
