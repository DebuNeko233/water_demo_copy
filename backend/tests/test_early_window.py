"""独立触发短窗只提前确认。整秒证据、换片和恢复仍沿用原始时钟。"""
import numpy as np
import pytest

from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.sample_check.stream import SampleStream


def stream(**kwargs):
    cfg = SampleSettings(**kwargs)
    engine = SampleStream(cfg)
    engine.steps = None
    return engine


def sweep(side=0, *, gated=True):
    x = np.linspace(-1, 1, 181)
    y = .2 + 2 * np.clip((.75 - np.abs(x)) * 4, 0, 1)
    if side:
        y += .25 * np.maximum(0., 1 - abs(x - side * .4) / .08)
    return x, y, np.full(len(x), gated)


def feed(engine, i, block, ms=20):
    size = len(block[0])
    engine._trigger(i * size, (i + 1) * size, i * ms, [block])


def test_cross_at_half_second_without_regular_votes_or_reference_learning():
    engine = stream()
    x, y, valid = sweep()
    for i in range(51):
        arc = .2 + np.maximum(0, 1 - (x/.6)**2) * (1 + .7 * (-1)**i * x)
        feed(engine, i, (np.tile(x, 2), np.r_[y, arc], np.tile(valid, 2)), ms=10)
        if i < 50:
            assert not engine.finished
    row, = engine.finished
    assert row['early'] and row['status'] == 'NG' and row['checks']['central_cross']['hit']
    assert row['stop'] == .5 and row['end_sample'] == 50 * 362
    assert not engine.decision.confirm.history and engine.decision.cycle.ref is None


@pytest.mark.parametrize('side', [-1, 1])
def test_shoulder_alarm_then_three_regular_clean_windows(side):
    engine = stream()
    for i in range(201):
        feed(engine, i, sweep(side if i < 50 else 0))
    early, *rows = engine.finished
    assert early['early'] and early['checks']['shoulder']['hit']
    assert early['first_sample'] == 0 and early['end_sample'] == 25 * 181
    assert [row['stop'] for row in rows] == [1, 2, 3, 4]
    assert [row['status'] for row in rows] == ['NG', 'NG', 'NG', 'OK']
    assert [row['hit'] for row in rows] == [True, False, False, False]


@pytest.mark.parametrize('case', ['different', 'brief', 'gap', 'low_count', 'disabled', 'observe', 'high', 'empty'])
def test_single_or_ineligible_evidence_cannot_confirm(case):
    cfg = {'disabled': dict(check_modes={'shoulder': 'off'}),
           'observe': dict(check_modes={'shoulder': 'observe'}), 'high': dict(shoulder=20)}
    engine = stream(**cfg.get(case, {}))
    for i in range(26):
        if (case == 'gap' and 7 <= i < 20) or (case == 'low_count' and i % 2):
            continue
        side = 1 if i < 13 else {'different': -1, 'brief': 0}.get(case, 1)
        feed(engine, i, sweep(side, gated=case != 'empty' or i % 2 == 0))
    assert not engine.finished
    assert engine.decision.since is None


def test_catch_up_merges_only_late_refreshes_and_keeps_full_second():
    engine = stream()
    for i in range(51):
        engine.queue_ms = 180 if i < 29 else 0
        feed(engine, i, sweep(1))
    early, whole = engine.finished
    assert early['early'] and early['start'] == .1 and early['stop'] == .6
    assert whole['status'] == 'NG' and whole['first_sample'] == 0 and whole['end_sample'] == 50 * 181
    assert whole['shoulder_count'] == 50


def test_backlogged_stream_always_keeps_regular_confirmation():
    engine = stream()
    engine.queue_ms = 200
    for i in range(101):
        feed(engine, i, sweep(-1))
    assert [r['status'] for r in engine.finished] == ['WARMUP', 'NG']
    assert all(r['shoulder_count'] == 50 for r in engine.finished)


def test_late_baseline_drop_requires_regular_confirmation():
    engine = stream()
    x, y, gate = sweep()
    for i in range(251):
        feed(engine, i, (x, y - (.3 if 100 <= i < 150 else 0), gate))
    assert [r['stop'] for r in engine.finished] == [1, 2, 3, 4, 5]
    assert [r['hit'] for r in engine.finished] == [False, False, True, False, False]
    assert all(r['status'] != 'NG' for r in engine.finished)


def test_gap_does_not_combine_dense_half_windows():
    engine = stream()
    # 两边各 10 个真实尖角触发，之间有 310 ms 的采集空档。
    for i, ms in enumerate([*range(0, 100, 10), *range(400, 510, 10)]):
        engine._trigger(181*i, 181*(i+1), ms, [sweep(1)])
    assert not engine.finished
    assert engine.early.origin == 400


@pytest.mark.parametrize('mode', ['off', 'observe', 'decide'])
def test_observed_loss_must_not_block_enabled_shape_rule(mode):
    engine = stream(loss=80, check_modes={'loss': mode})
    engine.decision.cycle.ref = (.2, 4., 1.9)
    for i in range(26):
        feed(engine, i, sweep(1))
    assert bool(engine.finished) == (mode != 'decide')
    assert engine.decision.cycle.ref == (.2, 4., 1.9)
