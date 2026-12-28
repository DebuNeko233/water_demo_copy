"""用原始信号测试弱异常、启动瞬态和恢复，不依赖图像或现场文件。"""

import numpy as np
import pytest

from zhuru_wave_backend.services.raw_signal_simulation import generate
from zhuru_wave_backend.services.sample_check.cycle import Confirmation, Decisions
from zhuru_wave_backend.services.sample_check.metrics import evaluate, fine_gap
from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.sample_check.stability import nesting


def windows(data, rate=10000):
    cfg = SampleSettings()
    decision = Decisions(cfg)
    valid = np.ones(rate, dtype=bool)
    rows = []
    for i, part in enumerate(np.split(data, len(data) // rate)):
        raw = evaluate([(part[:, 1], part[:, 2], valid)], None, cfg)
        rows.append(decision.push(dict(raw, start=i, stop=i + 1)))
    return rows


@pytest.mark.parametrize('change', ['base', 'span', 'speed'])
def test_startup_transient_then_real_drop(change):
    data = generate('normal', 42, 10, 10000)
    if change == 'base':
        data[:10000, 2] += 0.35
    elif change == 'span':
        data[10000:20000, 1] *= 0.65
    else:
        data[:10000, 1:] = generate('normal', 42, 1, 15000)[:10000, 1:]
    data[50000:70000, 2] -= 0.20
    rows = windows(data)
    # 仅观察的扫速变化不应阻止其他检测项建立基准。
    assert rows[1]['status'] == ('OK' if change == 'speed' else 'WARMUP')
    assert not any(r['status'] == 'NG' for r in rows[:5])
    assert rows[4]['status'] == 'OK'
    assert rows[6]['status'] == 'NG' and rows[6]['stability_hit']
    assert rows[-1]['status'] == 'OK'


@pytest.mark.parametrize('rate,seed', [(10000, 42), (20000, 53), (40000, 401)])
@pytest.mark.parametrize('case', ['overlap', 'inner', 'drift', 'jitter', 'gain'])
def test_weak_faults_and_normal_motion(rate, seed, case):
    data = generate('normal', seed, 6, rate)
    part = data[2 * rate:]
    t, x, y = part.T
    if case == 'overlap':
        # 相邻上扫交替偏移，两中心只差 65 mV。
        slope = np.sign(np.diff(x, prepend=x[0]))
        sweep = np.cumsum((slope > 0) & (np.roll(slope, 1) < 0))
        x += np.where(sweep % 2, 0.0325, -0.0325)
    elif case == 'inner':
        part[:, 1:] = generate('inner_shift', seed, 4, rate)[:, 1:]
    elif case == 'drift':
        x += 0.22 * np.sin(2 * np.pi * 1.2 * t)
    elif case == 'jitter':
        x += np.random.default_rng(seed).normal(0, 0.026, len(x))
    else:
        y[:] = 0.2 + (y - 0.2) * (0.85 + 0.3 * np.sin(2 * np.pi * 3 * t))
    rows = windows(data, rate)
    assert rows[1]['status'] == 'OK'
    if case in ('overlap', 'inner'):
        key = 'fine_gap_v' if case == 'overlap' else 'inner_shift_hit'
        assert sum(bool(r.get(key)) for r in rows[2:]) >= 2
        assert rows[-1]['status'] == 'NG'
    else:
        assert all(r['status'] == 'OK' for r in rows[1:])


def test_fine_gap_rejects_unresolved_or_inconsistent_groups():
    pairs = [(0.03 * (-1)**i, 3.4) for i in range(36)]
    assert fine_gap([pairs] * 3, 0.015)
    assert not fine_gap([pairs] * 3, 0.025)
    assert not fine_gap([pairs[:22]] * 3, 0)
    assert not fine_gap([sorted(pairs)] * 3, 0)
    assert not fine_gap([pairs, pairs, [(c + 0.02, w) for c, w in pairs]], 0)
    assert not fine_gap([pairs, pairs, [(0, w) for _, w in pairs]], 0)


def test_inner_shift_needs_consistent_direction_and_protrusion():
    pairs = [(0.13 if w < 0.76 else 0, w) for w in np.linspace(0.30, 1, 80)]
    cfg = SampleSettings()
    assert nesting([pairs] * 3, cfg)['inner_shift_hit']
    assert not nesting([pairs, pairs, [(-c, w) for c, w in pairs]], cfg)['nest_hit']
    assert not nesting([pairs] * 3, SampleSettings(protrusion=12))['nest_hit']


def test_weak_hits_need_similar_separation_across_windows():
    confirm = Confirmation()
    assert confirm.push(True, 0.18) is None
    assert confirm.push(False) is None
    assert confirm.push(True, 0.10) is None
    assert confirm.push(True, 0.11) is True
    assert [confirm.push(False) for _ in range(3)] == [True, True, False]
    assert confirm.push(True, 0.08) is None
    assert confirm.push(None) is None
    assert confirm.push(True, 0.08) is None
    assert confirm.push(False) is None
    assert confirm.push(True, 0.09) is True
