"""实时时钟、故障恢复和输入边界。测试不需要 USB 和 Windows 驱动。"""
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import threading
import time

from fastapi.testclient import TestClient
import numpy as np
import pytest

from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services import acquisition
from zhuru_wave_backend.services.acquisition import Acquisition, Chunk, HEADER, decode
from zhuru_wave_backend.services.live_wave_capture import LiveWaveCapture
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.wave_errors import InvalidFrame
from zhuru_wave_backend.services.waveform_detection import WaveLayout, BaselineROI


def signal(seq, n=400, start=None, rate=10000):
    values = np.zeros((n,2),dtype='<f4')
    values[:,0] = np.linspace(-1,1,n)
    values[:,1] = 1.55
    values.flags.writeable = False
    return Chunk(seq, seq*n if start is None else start, rate, values, 42, time.monotonic())


def test_queue_drops_oldest_and_rejects_expired():
    reader = Acquisition(VideoSourceSettings(kind='live_demo'), capacity=3)
    for i in range(25):
        reader.publish(signal(i))
    first, stats = reader.take(0)
    assert first.sequence==22 and stats['queued']==2 and stats['dropped']==22
    assert stats['received_blocks']==25 and stats['queue_peak']==stats['capacity']==3
    assert stats['dropped_full']==22 and stats['dropped_expired']==stats['dropped_restart']==0
    reader.take(0)
    reader.take(0)
    from dataclasses import replace
    reader.publish(replace(signal(25),received=time.monotonic()-1))
    missing, stats = reader.take(0)
    assert missing is None and stats['dropped']==23
    assert stats['dropped_expired']==1 and stats['queue_peak']==3 and stats['queued']==0
    reader.close()


def test_history_reset_on_loss_and_clock_changes():
    cap = LiveWaveCapture(VideoSourceSettings(kind='live_demo',raw_window_s=.08),start=False)
    stats = cap.reader.stats()
    cap.accept(signal(0),stats)
    assert cap.quality=='ACQUISITION_FILLING'
    cap.accept(signal(1),stats)
    assert cap.quality=='' and cap.summary['geometry_samples']==800
    cap.accept(signal(2),stats)
    assert cap.summary['geometry_start']==400 and cap.summary['start_index']==800
    for chunk in (signal(4),signal(5,start=5000),signal(6,start=5400,rate=20000)):
        cap.accept(chunk,stats)
        assert cap.quality=='ACQUISITION_GAP' and cap.summary['geometry_samples']==400
    cap.accept(None,{**stats,'offline':True,'restarts':1})
    assert not cap.preview().any() and cap.summary is None and cap.quality=='ACQUISITION_OFFLINE'
    cap.accept(signal(0),{**stats,'restarts':1})
    assert cap.summary['geometry_samples']==400 and cap.quality=='ACQUISITION_FILLING'
    cap.release()


def test_producer_recovers_without_replaying_buffer(monkeypatch):
    called = []
    ready = threading.Event()
    def source(settings, stop):
        called.append(1)
        if len(called)==1:
            yield signal(90)
            raise OSError()
        yield signal(0)
        ready.set()
        stop.wait(2)
    monkeypatch.setattr(acquisition,'simulated',source)
    reader = Acquisition(VideoSourceSettings(kind='live_demo'))
    reader.start()
    try:
        assert ready.wait(3)
        block, stats = reader.take()
        assert block.sequence==0 and stats['restarts']==1 and stats['dropped']==1
        assert not stats['offline']
        assert stats['dropped_restart']==1 and stats['dropped_full']==stats['dropped_expired']==0
    finally:
        reader.close()
    assert not reader.worker.is_alive()


@pytest.mark.parametrize('change',[{'version':2},{'mask':1},{'n':0},{'n':8193},
                                    {'rate':float('nan')},{'magic':b'FAKE'}])
def test_invalid_packet(change):
    header = dict(magic=b'ZVB1',version=1,mask=3,n=1,seq=1,start=0,host=1,rate=1250000)
    header.update(change)
    with pytest.raises(ValueError):
        decode(BytesIO(HEADER.pack(*header.values())),3)


def test_incomplete_and_nonfinite_packet():
    header = HEADER.pack(b'ZVB1',1,3,1,0,0,1000,1250000)
    for data in (header[:12],header+b'abc'):
        with pytest.raises(EOFError):
            decode(BytesIO(data),3)
    with pytest.raises(ValueError):
        decode(BytesIO(header+np.array([0,np.inf],dtype='<f4').tobytes()),3)


def test_native_protocol_fixture(tmp_path):
    compiler=shutil.which('c++')
    if not compiler:
        pytest.skip('C++ compiler unavailable')
    program = tmp_path/'protocol'
    cpp = Path(__file__).resolve().parents[1]/'native/capture.cpp'
    subprocess.run([compiler,'-std=c++20','-DZV_PROTOCOL_TEST',str(cpp),'-o',str(program)],check=True)
    command = [str(program), '7', '1250000', '8', '8', '8', '8']
    for args, size in [([], 4096), (['4096'], 4096), (['8192'], 8192)]:
        pipe = BytesIO(subprocess.check_output(command + args))
        for i in range(3):
            block = decode(pipe, 7, size)
            assert block.sequence == i and block.start == i*size and block.rate == 1250000
            assert block.samples.shape == (size, 3) and not block.samples.flags.writeable
            assert np.all(block.samples == i)
        assert not pipe.read()
    for invalid in ('0', '4097', '8192x', '16384'):
        assert subprocess.run(command + [invalid]).returncode == 2


@pytest.mark.parametrize('expected, received', [(8192, 4096), (4096, 8192), (8192, 8191)])
def test_wrong_hardware_length_is_rejected_before_reading_samples(expected, received):
    header = HEADER.pack(b'ZVB1', 1, 7, received, 0, 0, 1000, 1250000)
    with pytest.raises(ValueError, match='采集块头'):
        decode(BytesIO(header), 7, expected)


def test_hardware_mask_ttl_and_independent_triggers(monkeypatch,tmp_path):
    source = VideoSourceSettings(kind='hantek',scan_channel='Y2',beam_channel='Y1',ttlb_channel='X1')
    exe = tmp_path/'missing'
    monkeypatch.setattr(acquisition,'DRIVER',exe)
    with pytest.raises(InvalidFrame):
        Acquisition(source).start()
    cap = LiveWaveCapture(source,start=False)
    assert cap.reader.mask==11
    for i in range(2):
        samples = np.array([[0.,1.,-1.],[.2,1.,1.],[1.,1.,1.]],dtype='f4')
        cap.accept(Chunk(i,i*3,1250000,samples,1000+i,time.monotonic()),cap.reader.stats())
        assert cap.quality=='ACQUISITION_CONTINUITY_UNVERIFIED'
        assert cap.summary['valid']==1 and cap.summary['mean_scan']==-1.
        assert cap.summary['geometry_samples']==3 and cap.summary['triggers']==1
        assert cap.summary['host_first_ms']==1000+i
    cap.release()


@pytest.mark.parametrize('params', [
    {'ttlb_channel':'Y1'}, {'device_ranges':[0,1,2,12]}, {'device_rate':123},
    {'kind':'live_demo','raw_window_s':2,'demo_duration':1}])
def test_source_settings(params):
    with pytest.raises(ValueError):
        VideoSourceSettings(**{'kind':'hantek',**params})


def configure(client,kind='live_demo'):
    def post(route, **data):
        r=client.post('/api/'+route,json=data)
        assert r.status_code==200, r.text[:140]
        return r.json()
    dev=post('users/setup',password='phase-two-test')['admin_token']
    post('video/source/save',admin_token=dev,source={'kind':kind,'raw_window_s':.08})
    layout=WaveLayout(640,480,320,72,192,408,256,196,140,BaselineROI(64,412,512,32))
    profile={'layout':asdict(layout),'settings':{'raw_check':{'mode':'observe'},'algorithm_modes':{'contour':'off'},'recover_hold_s':0}}
    post('waveform/profile/save',admin_token=dev,profile=profile)
    return dev,post


def test_background_detection_without_pull_and_reopen(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR',str(tmp_path))
    with TestClient(create_app()) as c:
        dev, post = configure(c)
        shot=post('video/snapshot',admin_token=dev,time_s=0)
        assert shot['width']==640 and shot['height']==480
        data=post('waveform/open',detecting=True)
        sid=data['session_id']
        assert data['is_live'] and not data['duration_s']
        assert data['frame']['result']['reason']=='ACQUISITION_FILLING'
        stream=c.app.state.wave_stream
        reader=stream._cap.reader
        # 仅查询状态，不消费检测结果。
        deadline=time.monotonic()+4
        while time.monotonic()<deadline:
            status=post('waveform/acquisition/status',session_id=sid)
            if status['frame_index']>=5:
                break
            time.sleep(.05)
        assert status['frame_index']>=5 and not status['failed']
        assert status['detecting'] and status['sample_rate']==20000
        assert 1 <= status['queue_peak'] <= status['capacity'] == 16
        assert status['received_blocks'] >= status['queue_peak']
        assert status['dropped'] == sum(status[k] for k in ('dropped_full','dropped_expired','dropped_restart'))
        packet=post('video/next',session_id=sid)
        assert packet['display']['batches'] and packet['result']['signal']['samples']==round(status['sample_rate']/30)
        assert packet['result']['acquisition']['analyzed_ms']>=status['received_ms']
        post('video/snapshot',admin_token=dev)
        assert stream._cap.reader is reader
        assert c.post('/api/video/seek',json={'admin_token':dev,'session_id':sid,'time_s':0}).status_code==422
        post('video/detection/stop',session_id=sid)
        assert post('video/next',session_id=sid)['result']['status']=='PAUSED'
        post('video/detection/start',session_id=sid)
        assert post('video/next',session_id=sid)['detecting']
        second=post('waveform/open',detecting=True)['session_id']
        assert sid!=second and not reader.worker.is_alive()
        assert c.post('/api/waveform/acquisition/status',json={'session_id':sid}).status_code==409
        reader=stream._cap.reader
    assert not reader.worker.is_alive()


def test_disconnect_clears_live_verdict(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR',str(tmp_path))
    release=threading.Event()
    def unstable(cfg,stop):
        for i in range(5):
            yield signal(i)
            stop.wait(.03)
        release.wait(2)
        raise OSError()
    monkeypatch.setattr(acquisition,'simulated',unstable)
    with TestClient(create_app()) as c:
        _,post=configure(c)
        sid=post('waveform/open',detecting=True)['session_id']
        deadline=time.monotonic()+3
        while True:
            r=post('video/next',session_id=sid)['result']
            if r['status'] in ('OK','NG'):
                break
            assert time.monotonic()<deadline
        release.set()
        while True:
            r=post('video/next',session_id=sid)['result']
            if r['reason'] in ('ACQUISITION_OFFLINE','ACQUISITION_GAP','ACQUISITION_WAITING'):
                break
            assert time.monotonic()<deadline
        assert r['status']=='UNKNOWN' and r['abnormal_run_s']==0


def test_hardware_region_mode_keeps_verdict_and_releases_on_close(monkeypatch,tmp_path):
    monkeypatch.setenv('APP_DATA_DIR',str(tmp_path))
    monkeypatch.setattr(acquisition, 'WINDOWS', True)
    for name in acquisition.CAPTURE_DLLS:
        (tmp_path/name).touch()
    driver = tmp_path/'fixture'
    driver.touch()
    monkeypatch.setattr(acquisition,'DRIVER',driver)
    stopped = threading.Event()
    def packets(reader):
        try:
            i=0
            while not reader.stop.is_set():
                yield signal(i)
                i+=1
                reader.stop.wait(.04)
        finally:
            stopped.set()
    monkeypatch.setattr(Acquisition,'_device',packets)
    with TestClient(create_app()) as c:
        dev,post=configure(c,'hantek')
        first=post('waveform/open',detecting=True)
        sid=first['session_id']
        for packet in [first['frame'], post('video/next',session_id=sid)]:
            r=packet['result']
            assert r['status']=='OK' and r['abnormal_run_s']==0.
            assert r['continuity_unverified'] and r['raw_check']['mode']=='observe'
            assert r['acquisition']['quality']=='ACQUISITION_CONTINUITY_UNVERIFIED'
            assert r['signal']['geometry_samples']==400
        post('video/stop',session_id=sid,admin_token=dev)
        assert stopped.wait(1)
        driver.unlink()
        assert c.post('/api/waveform/open',json={'detecting':True}).status_code==422


def test_reconnect_discards_old_position_samples():
    from zhuru_wave_backend.services.raw_signal_simulation import generate

    src = VideoSourceSettings(kind='hantek')
    cap = LiveWaveCapture(src, start=False)
    samples = generate('normal', 42, 1, 10000)[:, 1:3].astype('<f4')
    clock = time.monotonic()
    stats = cap.reader.stats()
    try:
        cap.accept(Chunk(0, 0, 10000, samples[:4000], 0, clock), stats)
        assert cap.pipeline.points.fit(src) is not None
        cap.accept(None, dict(stats, restarts=1, offline=True))
        # 短于定位窗的断线。首个新触发不足以定框，不能借用旧块。
        resumed = dict(stats, restarts=1)
        cap.accept(Chunk(0, 0, 10000, samples[:100], 320, clock + .32), resumed)
        assert cap.pipeline.points.fit(src) is None
        assert len(cap.pipeline.points.blocks) == 1
        cap.accept(Chunk(1, 100, 10000, samples[100:4000], 350, clock + .35), resumed)
        assert len(cap.pipeline.points.blocks) == 2
        assert cap.pipeline.points.fit(src) is not None
    finally:
        cap.release()


@pytest.mark.parametrize('stop_while_offline', [False, True])
def test_hardware_reconnect_respects_detection_state(monkeypatch, tmp_path, stop_while_offline):
    from zhuru_wave_backend.services.raw_signal_simulation import generate

    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(acquisition, 'check_capture', lambda: None)
    samples = generate('normal', 42, 4, 10000)[:, 1:3].astype('<f4')
    unplug, reconnect = threading.Event(), threading.Event()

    def packets(reader):
        # 只模拟硬件读管道。重试、检测和 API 仍走原会话。
        if reader.restarts:
            while not reconnect.is_set():
                if reader.stop.wait(.02):
                    return
        i = 0
        while not reader.stop.wait(.025):
            if not reader.restarts and unplug.is_set():
                raise EOFError()
            first = i * 1000 % len(samples)
            yield Chunk(i, i * 1000, 10000, samples[first:first+1000], i * 100, time.monotonic())
            i += 1

    monkeypatch.setattr(Acquisition, '_device', packets)
    with TestClient(create_app()) as client:
        dev, post = configure(client, 'hantek')
        post('waveform/profile/save', admin_token=dev, profile={})
        sid = post('waveform/open', detecting=True)['session_id']

        def wait_for(predicate):
            deadline = time.monotonic() + 5
            while True:
                packet = post('video/next', session_id=sid)
                result = packet['result']
                assert result['session_id'] == sid
                if predicate(result):
                    return packet
                assert time.monotonic() < deadline, result['reason']

        wait_for(lambda r: r['status'] == 'OK')
        unplug.set()
        lost = wait_for(lambda r: r['reason'] == 'ACQUISITION_OFFLINE')
        assert lost['detecting'] and lost['result']['status'] == 'UNKNOWN'
        assert lost['result']['abnormal_run_s'] == 0 and not lost['display']['batches']
        if stop_while_offline:
            post('video/detection/stop', session_id=sid)
        reconnect.set()
        resumed = wait_for(lambda r: not r['acquisition']['offline'])
        assert resumed['detecting'] == (not stop_while_offline)
        assert resumed['result']['status'] == ('PAUSED' if stop_while_offline else 'WARMUP')
        if not stop_while_offline:
            wait_for(lambda r: r['status'] == 'OK')
        health = post('waveform/acquisition/status', session_id=sid)
        assert health['restarts'] == 1 and not health['failed'] and not health['offline']
        assert health['detecting'] == (not stop_while_offline)


def test_reference_invalidated_by_device_range_change(monkeypatch,tmp_path):
    monkeypatch.setenv('APP_DATA_DIR',str(tmp_path))
    with TestClient(create_app()) as c:
        dev,post=configure(c,'hantek')
        changed=post('video/source/save',admin_token=dev,
                     source={'kind':'hantek','raw_window_s':.08,'device_ranges':[7,7,7,7]})
        assert changed['reference_invalidated']
        assert not post('video/source/save',admin_token=dev,
                        source=changed['source'])['reference_invalidated']


def test_bundled_capture_files_and_platform(monkeypatch):
    monkeypatch.setattr(acquisition, 'WINDOWS', False)
    with pytest.raises(InvalidFrame, match='Windows x64'):
        acquisition.check_capture()
    monkeypatch.setattr(acquisition, 'WINDOWS', True)
    acquisition.check_capture()
    for path in (acquisition.DRIVER, *(acquisition.DRIVER.with_name(n) for n in acquisition.CAPTURE_DLLS)):
        data = path.read_bytes()
        assert data[:2] == b'MZ'
        pe = int.from_bytes(data[60:64], 'little')
        assert data[pe:pe + 6] == b'PE\0\0\x64\x86'


def test_missing_capture_dll_is_reported_before_start(tmp_path, monkeypatch):
    exe = tmp_path / 'zv_capture.exe'
    exe.touch()
    monkeypatch.setattr(acquisition, 'DRIVER', exe)
    monkeypatch.setattr(acquisition, 'WINDOWS', True)
    with pytest.raises(InvalidFrame, match='HTHardDll.dll'):
        Acquisition(VideoSourceSettings(kind='hantek')).start()


def test_triggered_start_waits_for_window_then_locks_baseline(monkeypatch, tmp_path):
    from zhuru_wave_backend.services.raw_signal_simulation import generate

    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(acquisition, 'check_capture', lambda: None)
    samples = generate('normal', 42, 1, 10000)[:, 1:3].astype('<f4')
    # 首个触发虽可定框，但它的基线比后续触发更高，不能单独作为启动标定。
    samples[:1000, 1] += .08
    samples[5000:, 1] -= .15

    def packets(reader):
        for i in range(10):
            if reader.stop.wait(.035):
                return
            yield Chunk(i, i*1000, 10000, samples[1000*i:1000*(i+1)], i*35, time.monotonic())
        reader.stop.wait(3)

    monkeypatch.setattr(Acquisition, '_device', packets)
    with TestClient(create_app()) as c:
        dev, post = configure(c, 'hantek')
        post('waveform/profile/save', admin_token=dev, profile={})
        data = post('waveform/open', detecting=True)
        sid = data['session_id']
        result = data['frame']['result']
        assert not result.get('active_layout')
        deadline = time.monotonic() + 3
        while not result.get('active_layout') or (result.get('tracked_bounds') or [0, 0])[1] < 405:
            assert time.monotonic() < deadline
            result = post('video/next', session_id=sid)['result']
        assert 385 < result['active_layout']['baseline']['y'] < 400
        assert c.get('/api/waveform/profile').json()['layout'] is None


@pytest.mark.parametrize('kind', ['hantek', 'live_demo'])
def test_same_tick_frames_keep_order_and_sample_time(monkeypatch, kind):
    """同刻度的独立触发不能丢帧；模拟采样时长不受主机时钟影响。"""
    from types import SimpleNamespace
    from zhuru_wave_backend.services import video_stream
    from zhuru_wave_backend.services.waveform_detection import WaveSettings
    from test_monitor_phase_one import LAYOUT

    tick = 1024.
    coarse = time.monotonic()
    monkeypatch.setattr(video_stream, 'time', SimpleNamespace(
        perf_counter=lambda: tick, monotonic=lambda: coarse))
    stream = video_stream.PythonVideoStream()
    # 手动送入固定顺序的数据，避免线程调度和本机时钟精度影响用例。
    monkeypatch.setattr(stream, '_live_loop', lambda sid: None)
    source = VideoSourceSettings(kind=kind, raw_window_s=.04)

    def start():
        cap = LiveWaveCapture(source, start=False)
        monkeypatch.setattr(cap.reader, 'take', lambda: (signal(0), cap.reader.stats()))
        session = stream._open_capture(video_stream.WaveVideoOpenInput(detecting=True),
                                       source, LAYOUT, WaveSettings(), cap)
        return cap, session['frame']

    try:
        cap, first = start()
        times = [first['time_s']]
        assert times == [0.]
        for i in range(1, 9):
            if i == 4:
                tick += .125
            cap.accept(signal(i), cap.reader.stats())
            packet = stream._next_locked(with_preview=False, received=True)
            result = packet['result']
            t = packet['time_s']
            assert packet['frame_index'] == i
            assert t > times[-1]
            assert t == result['time_s'] == result['history'][-1]['time_s']
            assert stream._detector.last_time == (t if kind == 'hantek' else (i+1)*400/10000)
            assert result['acquisition']['host_ms'] == 42
            times.append(t)
        assert 0 < times[3] < 1e-9
        assert times[4] == .125
        assert times[-1] - .125 < 1e-9
        stream.close()
        _, reopened = start()
        assert reopened['time_s'] == 0 and reopened['frame_index'] == 0
    finally:
        stream.close()


def test_live_clock_does_not_count_burst_as_alarm_duration(monkeypatch):
    from types import SimpleNamespace
    from zhuru_wave_backend.services import video_stream

    monkeypatch.setattr(video_stream, 'time', SimpleNamespace(perf_counter=lambda: 10.))
    stream = video_stream.PythonVideoStream()
    previous = stream._live_frame_time(10.25)
    for _ in range(10000):
        current = stream._live_frame_time(10.25)
        assert current > previous
        previous = current
    assert previous - .25 < 1e-9
    with pytest.raises(InvalidFrame):
        stream._live_frame_time(10.125)
    assert stream._live_frame_time(11.) == 1.


def test_capture_window_save_keeps_calibration_and_rejects_invalid_values():
    with TestClient(create_app()) as client:
        dev, post = configure(client, 'hantek')
        source = post('video/source/config', admin_token=dev)
        assert source['capture_window_ms'] == 250
        source['capture_window_ms'] = 120
        saved = post('video/source/save', admin_token=dev, source=source)
        assert not saved['reference_invalidated']
        assert saved['source']['raw_window_s'] == .08
        for value in (19, 2001, 250.5, '', None, True):
            bad = dict(source, capture_window_ms=value)
            assert client.post('/api/video/source/save', json=dict(admin_token=dev, source=bad)).status_code == 422
        assert post('video/source/config', admin_token=dev) == source


def test_queue_peak_survives_drain_and_resets_per_session():
    source = VideoSourceSettings(kind='live_demo')
    with pytest.raises(ValueError):
        Acquisition(source, capacity=0)
    reader = Acquisition(source)
    for i in range(20):
        reader.publish(signal(i))
    assert [reader.take(0)[0].sequence for _ in range(16)] == list(range(4, 20))
    stats = reader.stats()
    assert stats['queued'] == 0 and stats['queue_peak'] == 16
    assert stats['received_blocks'] == 20 and stats['dropped_full'] == stats['dropped'] == 4
    reader.close()
    assert Acquisition(source).stats()['queue_peak'] == 0


def test_hardware_display_throttle_preserves_all_new_samples(monkeypatch):
    from dataclasses import replace
    from zhuru_wave_backend.services.video_stream import PythonVideoStream, WaveVideoOpenInput
    from zhuru_wave_backend.services.waveform_detection import WaveSettings
    from test_monitor_phase_one import LAYOUT

    source = VideoSourceSettings(kind='hantek')
    cap = LiveWaveCapture(source, start=False)
    stream = PythonVideoStream()
    monkeypatch.setattr(stream, '_live_loop', lambda sid: None)
    monkeypatch.setattr(cap.reader, 'take', lambda: (replace(signal(0), host_ms=1000), cap.reader.stats()))
    try:
        stream._open_capture(WaveVideoOpenInput(detecting=True), source, LAYOUT, WaveSettings(), cap)
        fresh = []
        for i in range(1, 11):
            cap.accept(replace(signal(i), host_ms=1000+10*i), cap.reader.stats())
            result = stream._next_locked(with_preview=False, received=True)['result']
            assert result['signal']['start_index'] == 400*i
            assert stream._sample_stream.expected == 400*(i+1)
            assert result['raw_check']['windows'] == []
            if result['signal']['geometry_updated']:
                fresh.append(i)
        assert fresh == [4, 8]
        cap.accept(replace(signal(13), host_ms=1110), cap.reader.stats())
        row = stream._next_locked(with_preview=False, received=True)['result']
        assert row['reason'] == 'ACQUISITION_GAP' and row['status'] == 'UNKNOWN'
        assert stream._sample_stream.expected is None
    finally:
        stream.close()


@pytest.mark.parametrize('size', [4096, 8192])
def test_trigger_queue_limits_by_points_and_expires_after_device_stall(size):
    from dataclasses import replace
    reader = Acquisition(VideoSourceSettings(kind='hantek', device_block_size=size))
    capacity = reader.stats()['capacity']
    assert capacity * size == 160 * 8192
    for i in range(capacity + 1):
        reader.publish(replace(signal(i), received=time.monotonic()-1))
    block, state = reader.take(0)
    assert block is None and state['dropped_full'] == 1
    assert state['dropped_expired'] == capacity
    reader.close()


def test_hardware_short_backlog_remains_ordered_and_bounded():
    from dataclasses import replace
    reader = Acquisition(VideoSourceSettings(kind='hantek'))
    now = time.monotonic()
    for i, age in enumerate([2.2, 1.24, .89, .46, .01]):
        reader.publish(replace(signal(i), received=now-age))
    for expected in range(1, 5):
        chunk, stats = reader.take(0)
        assert chunk.sequence == expected
        assert stats['dropped_expired'] == 1 and not stats['dropped_full']
    assert stats['queued'] == 0
    reader.close()
