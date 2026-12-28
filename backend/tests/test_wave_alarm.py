from zhuru_wave_backend.services.wave_alarm import WaveAlarms, describe


def test_ng_is_latched_across_missing_frames_until_ok():
    alarms = WaveAlarms()
    captures = []
    def freeze():
        captures.append(len(captures) + 1)
        return {'frame': captures[-1]}

    for index, status in enumerate(['NG', 'NG', 'UNKNOWN', 'WARMUP', 'NG', 'OK', 'NG']):
        alarms.observe(dict(status=status, time_s=index * 11, active_layout={'width': 640}), None, False, freeze)
    assert captures == [1, 2]
    first = alarms.after(0)
    assert first['time_s'] == 0 and first['clock'] is None
    assert first['layout']['width'] == 640 and first['display'] == {'frame': 1}
    assert alarms.after(1)['time_s'] == 66 and alarms.latest == 2
    assert alarms.after(2) is None
    alarms.reset()
    assert not alarms.latest and alarms.after(0) is None
    alarms.observe(dict(status='NG', time_s=0), None, True, freeze)
    assert alarms.after(2)['clock']


def test_only_deciding_hits_are_reported():
    raw = dict(mode='decide', checks={
        'base_drop': dict(mode='decide', hit=True, title='基线下移'),
        'dual': dict(mode='decide', hit=True, title='交叉'),
        'inner_cross': dict(mode='observe', hit=True, title='内部波形交叉'),
        'notch': dict(mode='decide', hit=False, title='顶部局部缺口'),
    })
    assert describe(dict(raw_check=raw)) == (['基线下移', '交叉'], [1, 2, 3, 4, 5, 6, 7])
    assert describe(dict(bad_pairs=['3-4'], baseline_bad=True)) == (['基线越界', '镜像对称性异常'], [3, 4, 7])


def test_crossing_and_shoulder_hits_highlight_the_main_waveform():
    raw = dict(mode='decide', checks={
        'central_cross': dict(mode='decide', hit=True, title='中央内弧交叉'),
        'shoulder': dict(mode='decide', hit=True, title='肩部尖峰'),
    })
    assert describe(dict(raw_check=raw)) == (['中央内弧交叉', '肩部尖峰'], [3, 4, 5, 6])


def test_snapshot_failure_does_not_interrupt_detection():
    def fail():
        raise ValueError('frame unavailable')

    alarms = WaveAlarms()
    alarms.observe(dict(status='NG', time_s=2, baseline_bad=True), None, False, fail)
    assert alarms.after(0)['titles'] == ['基线越界']
    assert 'display' not in alarms.after(0)
    alarms.observe(dict(status='OK', time_s=3), None, False, fail)
    assert not alarms.active


def test_merge_from_first_ok_is_inclusive_and_restarts_on_each_recovery():
    alarms = WaveAlarms()
    for t, status, expected in [
        (0, 'NG', 1), (23, 'NG', 1), (24, 'OK', 1), (30, 'OK', 1),
        (34, 'NG', 2), (35, 'OK', 2), (43, 'NG', 3),
        (50, 'OK', 3), (59, 'OK', 3), (60.01, 'NG', 4),
    ]:
        alarms.observe(dict(status=status, time_s=t), None, False, lambda: {'t': t})
        assert alarms.latest == expected
        assert alarms.incident_id == (1 if t < 60 else 4)
    assert alarms.after(0)['display'] == {'t': 43}
    assert alarms.after(3)['display'] == {'t': 60.01}


def test_only_new_confirmed_hit_windows_refresh_an_existing_incident():
    alarms = WaveAlarms()
    frozen = []

    def send(t, stop, hit=True):
        row = dict(status='NG', stop=stop, end_sample=stop*100, hit=hit)
        raw = dict(row, mode='decide', windows=[row] if stop else [])
        alarms.observe(dict(status='NG', time_s=t, raw_check=raw), None, False,
                       lambda: frozen.append(t) or dict(t=t))

    send(1, 1)
    for i in range(29):
        send(1+(i+1)/30, 0)
    send(2, 1)
    send(3, 2, False)
    send(4, 3, False)
    assert alarms.latest == 1 and frozen == [1]
    send(5, 4)
    assert alarms.latest == 2 and alarms.incident_id == 1 and frozen == [1, 5]
    assert alarms.after(1)['display'] == {'t': 5}
    assert len(alarms.events) == 1


def test_legacy_reminders_use_new_geometry_and_limit_notification_rate():
    alarms = WaveAlarms()
    for i in range(61):
        alarms.observe(dict(status='NG', time_s=i/30, bad_regions=[3], signal={'geometry_start': i}),
                       None, False, lambda: None)
    alarms.observe(dict(status='NG', time_s=4, bad_regions=[3], signal={'geometry_start': 60}),
                   None, False, lambda: None)
    alarms.observe(dict(status='NG', time_s=5, bad_regions=[]), None, False, lambda: None)
    assert alarms.latest == 3 and alarms.incident_id == 1


def _window(start, stop, *keys, early=False, status='NG'):
    titles = {'central_cross': '中央内弧交叉', 'shoulder': '肩部尖峰', 'base_drop': '基线下移'}
    checks = {k: dict(mode='decide', hit=True, title=titles[k]) for k in keys}
    return dict(start=start, stop=stop, first_sample=round(start*1000), end_sample=round(stop*1000),
                early=early, status=status, hit=bool(keys), checks=checks)


def _send(alarms, frozen, *windows):
    last = windows[-1]
    raw = dict(last, mode='decide', windows=windows)
    result = dict(status=last['status'], time_s=last['stop'], raw_check=raw)
    alarms.observe(result, None, True, lambda: frozen.append(last['stop']) or dict(t=last['stop']))


def test_early_suppresses_only_the_next_overlapping_window_with_no_new_deciding_hits():
    alarms, frozen = WaveAlarms(), []
    _send(alarms, frozen, _window(.4, .9, 'central_cross', 'shoulder', early=True))
    whole = _window(0, 1, 'central_cross')
    whole['checks']['base_drop'] = dict(mode='observe', hit=True, title='基线下移')
    _send(alarms, frozen, whole)
    assert alarms.latest == 1 and alarms.after(1) is None
    _send(alarms, frozen, _window(1, 2, 'central_cross'))
    assert alarms.latest == 2 and alarms.incident_id == 1 and frozen == [.9, 2]


def test_early_does_not_mask_new_checks_or_adjacent_windows():
    for early_stop, start in ((.9, 0), (1., 1)):
        alarms, frozen = WaveAlarms(), []
        _send(alarms, frozen, _window(early_stop-.5, early_stop, 'shoulder', early=True))
        keys = ['shoulder', 'base_drop'] if start == 0 else ['shoulder']
        _send(alarms, frozen, _window(start, start+1, *keys))
        assert alarms.latest == 2 and alarms.incident_id == 1
        assert alarms.after(1)['titles'] == (['肩部尖峰', '基线下移'] if start == 0 else ['肩部尖峰'])


def test_multiple_windows_in_one_frame_alert_once_for_actual_hit_and_keep_recovery():
    for status in ('NG', 'WARMUP', 'UNKNOWN', 'OK'):
        alarms, frozen = WaveAlarms(), []
        early = _window(.4, .9, 'central_cross', early=True)
        last = _window(0, 1, status=status)
        _send(alarms, frozen, early, last)
        assert frozen == [1] and alarms.latest == 1
        assert alarms.after(0)['titles'] == ['中央内弧交叉']
        assert alarms.active == (status != 'OK')
        _send(alarms, frozen, _window(1, 2))
        assert alarms.latest == 1 and frozen == [1]


def test_multi_window_recovery_counts_from_first_ok_and_can_alert_next_incident():
    alarms, frozen = WaveAlarms(), []
    _send(alarms, frozen, _window(.4, .9, 'shoulder', early=True), _window(0, 1, 'shoulder'))
    _send(alarms, frozen, _window(1, 2, status='OK'), _window(2, 3, status='WARMUP'))
    _send(alarms, frozen, _window(13, 14, 'central_cross'))
    assert frozen == [1, 14] and alarms.incident_id == 2
    assert alarms.after(0)['titles'] == ['肩部尖峰']
    assert alarms.after(1)['titles'] == ['中央内弧交叉']
