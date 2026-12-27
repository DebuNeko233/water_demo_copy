from zhuru_wave_backend.services.wave_alarm import WaveAlarms, describe


def test_ng_is_latched_across_missing_frames_until_ok():
    alarms = WaveAlarms()
    captures = []
    def freeze():
        captures.append(len(captures) + 1)
        return {'frame': captures[-1]}

    for index, status in enumerate(['NG', 'NG', 'UNKNOWN', 'WARMUP', 'NG', 'OK', 'NG']):
        alarms.observe(dict(status=status, time_s=index, active_layout={'width': 640}), None, False, freeze)
    assert captures == [1, 2]
    first = alarms.after(0)
    assert first['time_s'] == 0 and first['clock'] is None
    assert first['layout']['width'] == 640 and first['display'] == {'frame': 1}
    assert alarms.after(1)['time_s'] == 6 and alarms.latest == 2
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
    assert describe(dict(raw_check=raw)) == (['基线下移', '交叉'], [7])
    assert describe(dict(bad_pairs=['3-4'], baseline_bad=True)) == (['基线越界', '镜像对称性异常'], [3, 4, 7])


def test_snapshot_failure_does_not_interrupt_detection():
    def fail():
        raise ValueError('frame unavailable')

    alarms = WaveAlarms()
    alarms.observe(dict(status='NG', time_s=2, baseline_bad=True), None, False, fail)
    assert alarms.after(0)['titles'] == ['基线越界']
    assert 'display' not in alarms.after(0)
    alarms.observe(dict(status='OK'), None, False, fail)
    assert not alarms.active
