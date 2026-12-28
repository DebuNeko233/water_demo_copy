"""中央弧对换序只使用同一扫描内的实测点及足够多的可比弧。"""
import numpy as np
import pytest

from zhuru_wave_backend.services.sample_check.central import central_cross
from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.sample_check.metrics import evaluate
from zhuru_wave_backend.services.sample_check.stream import SampleStream


def arc(tilt, *, center=0., scale=1., height=1., offset=0.):
    x = np.linspace(-1, 1, 181)
    z = np.maximum(0, 1 - (x / .6)**2)
    y = .2 + height * z * (1 + tilt * x)
    return center + x * scale, offset + y * scale, np.ones(len(x), dtype=bool)


def assess(arcs, *, center=0., scale=1., offset=0., mode='decide', **limits):
    cfg = SampleSettings(check_modes={'central_cross': mode}, **limits)
    out = dict(baseline_bounds=(center - scale, center + scale), base=.2*scale+offset, height=2*scale)
    return central_cross(arcs, cfg, out), out


def test_order_exchange_and_independent_switch():
    args = dict(center=5., scale=2.3, offset=-1.)
    data = [arc(.7*(-1)**i, **args) for i in range(16)]
    for mode in ('off', 'observe', 'decide'):
        hit, out = assess(data, mode=mode, **args)
        assert hit == (mode == 'decide')
        if mode == 'off':
            assert 'central_cross_share' not in out and 'checks' not in out
        else:
            assert out['checks']['central_cross']['hit']
            assert out['central_cross_arcs'] == 16 and out['central_cross_pairs'] == 120
            assert out['central_cross_share'] == pytest.approx(100 * 64 / 120)
            assert out['central_cross_p80'] > 15
    assert not assess(data, central_share=60, **args)[0]
    assert not assess(data, central_cross=70, **args)[0]


def test_reject_isolated_bad_arc_parallel_and_unmatched_heights():
    isolated = [arc(.7)] + [arc(-.7)] * 7
    assert not assess(isolated)[0]
    parallel = [arc(.1, height=1.05)] * 6 + [arc(.1)] * 6
    assert assess(parallel)[1]['central_cross_share'] == 0.
    mismatched = [arc(.7, height=1.22)] * 6 + [arc(-.7, height=.8)] * 6
    assert assess(mismatched)[1]['central_cross_share'] == 0.
    assert not assess([arc(.06*(-1)**i) for i in range(20)])[0]


def test_cannot_construct_arc_from_different_triggers_or_gate_gaps():
    data = [arc(.7 * (-1)**i) for i in range(20)]
    halves = [tuple(v[s] for v in block) for block in data for s in (slice(90), slice(90, None))]
    assert 'checks' not in assess(halves)[1]
    for _, _, gate in data:
        gate[78:102] = False
    assert 'checks' not in assess(data)[1]
    assert 'checks' not in assess([arc(.7 * (-1)**i) for i in range(7)])[1]


def test_confirmed_windows_without_dual_groups_and_independent_of_clipped_path():
    cfg = SampleSettings()
    x = np.linspace(-1, 1, 181)
    outer = x, .2 + 2 * np.clip((.75 - np.abs(x)) * 4, 0, 1), np.ones(len(x), dtype=bool)
    # 每个独立触发均含完整外轨和内弧，没有两组不同的外轨中心。
    blocks = [tuple(np.concatenate(items) for items in zip(outer, arc(.7 * (-1)**i))) for i in range(25)]
    st = SampleStream(cfg)
    st.steps = None
    for i in range(51):
        st._trigger(362*i, 362*(i+1), i*40, [blocks[i % len(blocks)]])
    warmup, confirmed = st.finished
    assert warmup['status'] == 'WARMUP' and confirmed['status'] == 'NG'
    assert confirmed['checks']['central_cross']['hit']
    assert not confirmed['checks']['dual']['hit']
    clipped = [(x, np.minimum(y, 1.27), gate) for x, y, gate in blocks]
    partial = evaluate(clipped, (.01, .01), cfg)
    assert partial['quality'] == 'top_clipped' and 'central_cross' not in partial['checks']


def test_only_central_requires_measured_arcs_before_reporting_normal():
    switches = dict.fromkeys(SampleSettings().check_modes, 'off')
    switches['central_cross'] = 'decide'
    cfg = SampleSettings(check_modes=switches)
    x = np.linspace(-1, 1, 181)
    outer = x, .2 + 2 * np.clip((.75 - np.abs(x)) * 4, 0, 1), np.ones(len(x), dtype=bool)
    # 只有完整的宽轮廓，但没有可比内弧。只启用该项时不能判正常。
    out = evaluate([outer] * 25, None, cfg)
    assert out['hit'] is None and out['quality'] == 'few_contours'
    for tilt, expected in ((.05, False), (.7, True)):
        arcs = [arc(tilt*(-1)**i) for i in range(16)]
        row = evaluate([outer] * 25 + arcs, None, cfg)
        assert row['quality'] == 'ok' and row['hit'] is expected


@pytest.mark.parametrize('mode', ['decide', 'observe', 'off'])
def test_sparse_triggers_only_pool_for_active_central_rule(mode):
    x = np.linspace(-1, 1, 181)
    outer = x, .2 + 2 * np.clip((.75 - np.abs(x)) * 4, 0, 1), np.ones(len(x), dtype=bool)
    st = SampleStream(SampleSettings(check_modes={'central_cross': mode}))
    st.steps = None
    for i in range(33):
        # 单秒仅 4 条内弧，相邻两秒合并后有 8 条可比较的内弧。
        v = arc(.7 * (-1)**(i//2)) if i % 2 == 0 else outer
        block = tuple(np.concatenate(items) for items in zip(outer, outer, v))
        st._trigger(i*543, (i+1)*543, i*125, [block])
    if mode == 'decide':
        assert [(r['start'], r['stop']) for r in st.finished] == [(0, 2), (2, 4)]
        assert [r['status'] for r in st.finished] == ['WARMUP', 'NG']
    else:
        assert [r['status'] for r in st.finished] == ['WARMUP', 'OK', 'OK', 'OK']
