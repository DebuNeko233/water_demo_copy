"""只从未丢失的轮廓取证，点数稀疏、跨块、缺索引和削底要分别处理。"""

from types import SimpleNamespace

import numpy as np
import pytest

from zhuru_wave_backend.services.incident_capture import IncidentCapture
from zhuru_wave_backend.services.sample_check import legacy
from zhuru_wave_backend.services.sample_check.clipped import side_levels
from zhuru_wave_backend.services.sample_check.cycle import Decisions
from zhuru_wave_backend.services.sample_check.metrics import evaluate
from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.sample_check.stream import SampleStream

CFG = SampleSettings()
STEP = legacy.STEP


def sweep(offset=0, length=512):
    x = np.linspace(-1.5, 1.5, length)
    y = np.minimum(2.5 * np.maximum(1 - (x / 1.2)**2, 0) + .3, STEP * 127)
    return x + offset, y, np.ones(length, dtype=bool)


def check(blocks):
    return evaluate(blocks, (STEP, STEP), CFG)


def test_side_levels_separate_left_from_right_and_require_two_supported_heights():
    # 左端点在 -1 和 -0.875 之间往返，右端点固定在 1。
    left = [(0., 2.), (.0625, 1.875)] * 8
    right = [(-c, w) for c, w in left]
    assert side_levels([left, left, right], 0) == pytest.approx([.625, 0])
    assert side_levels([right, [], right], 0) == pytest.approx([0, .625])
    assert side_levels([right, left[:7], []], 0) is None
    assert side_levels([left] * 3, .2) is None
    # 不把窄内轨和孤立的远点当成持续波动。
    nested = [(0., 2.)] * 12 + [(0., 1.)] * 12 + [(.7, 2.)]
    assert side_levels([nested] * 3, 0) == [0, 0]


def test_clipped_and_full_waveforms_have_separate_confirmation():
    single = check([sweep()] * 24)
    assert single['quality'] == 'top_clipped' and single['hit'] is None and not single['sparse']
    assert single['n50'] == 24 and single['center_spread50'] == 0
    assert single['side_levels'] == [0, 0]
    split = check([sweep(-.24), sweep(.24)] * 12)
    assert min(split['side_levels']) > 1
    assert split['center_hit'] and split['hit']
    assert 'shape_hit' not in split and 'slope' not in split
    dec = Decisions(CFG)
    normal = dict(quality='ok', hit=False, height=2., scan_span=3., base=.3)
    rows = [dec.push(dict(r, start=i, stop=i+1)) for i, r in
            enumerate([normal, normal, split, split, single, normal, normal])]
    assert [r['status'] for r in rows] == ['WARMUP', 'OK', 'WARMUP', 'NG', 'WARMUP', 'WARMUP', 'OK']
    assert rows[5]['status'] == 'WARMUP' and 'drop_v' not in rows[5]


def test_trend_or_single_outlier_does_not_match():
    for offsets in (np.linspace(-.3, .3, 32), [0.] * 31 + [.4], [-.23] * 16 + [.23] * 16):
        assert check([sweep(x) for x in offsets])['hit'] is None


@pytest.mark.parametrize('axis', ['scan', 'bottom', 'saturated', 'closed'])
def test_irrecoverable_input(axis):
    x, y, valid = sweep()
    if axis == 'scan':
        x[:20] = STEP * 127
    elif axis == 'bottom':
        y[:20] = -128 * STEP
    elif axis == 'closed':
        valid[:] = False
    else:
        y[:] = STEP * 127
    r = check([(x, y, valid)] * 16)
    assert r['quality'] in ('gate', 'clipping') and r['hit'] is None


def test_never_combine_rise_and_fall_across_triggers():
    blocks = []
    for offset in [-.28, .28] * 16:
        axes = sweep(offset)
        blocks.extend(tuple(a[s] for a in axes) for s in (slice(256), slice(256, None)))
    row = check(blocks)
    assert row['n50'] == 0 and row['sparse'] and row['hit'] is None
    assert row['side_levels'] is None


def test_partial_edges_require_gate_and_both_sides_repeated():
    def fragment(side, gate=True):
        x = np.linspace(-1.6, 1.6, 256)
        y = np.where(x * side > 1.2, STEP * 127, .3)
        valid = np.ones(len(x), bool)
        if gate:
            valid[120:135] = False
        return x, y, valid

    both = check([fragment(-1), fragment(1)] * 4)
    assert both['outer_hit'] is True and not both['center_hit'] and not both['n50']
    assert both['left_blocks'] == both['right_blocks'] == 4
    assert check([fragment(1)] * 8)['hit'] is None
    assert check([fragment(1)] * 15 + [fragment(-1)])['hit'] is None
    assert check([fragment(1), fragment(-1)] + [fragment(0)] * 6)['hit'] is None
    assert check([fragment(-1, False), fragment(1, False)] * 4)['hit'] is None


def legacy_pipe(shift=.27):
    axes = []
    for offset in [-shift, shift] * 96:
        x, y, _ = sweep(offset, legacy.BLOCK)
        axes.append(np.column_stack((x, y)))
    samples = np.rint(np.concatenate(axes) / STEP).astype('f4') * STEP
    meta = dict(format='zwraw-v1', source='hantek_sdk_direct_normal', total_frames=len(samples),
                continuity='UNVERIFIED_vendor_normal_trigger_windows_may_have_gaps')
    return SimpleNamespace(
        base=0, rate=1250000, limits=None, unverified=True, hi=len(samples),
        recording=SimpleNamespace(metadata=meta, index=None),
        blocks=lambda a, b: [samples[a:a+3117], samples[a+3117:b]],
        gated=lambda block: (block[:, 0], block[:, 1], np.ones(len(block), bool)),
    )


def test_legacy_grid_is_verified_and_has_no_host_times():
    pipe = legacy_pipe()
    stream = SampleStream(CFG)
    rows = []
    for start in range(0, pipe.hi, 12345):
        stream.feed(pipe, dict(start_index=start, samples=min(12345, pipe.hi-start), triggers=None))
        rows.extend(stream.finished)
    assert [r['status'] for r in rows] == ['WARMUP', 'NG']
    assert all(r['inferred_blocks'] and 'start' not in r and 'stop' not in r for r in rows)
    assert rows[1]['first_sample'] == legacy.GROUP and rows[1]['end_sample'] == pipe.hi
    # 回跳后不得继承上次的确认票。
    current = stream.feed(pipe, dict(start_index=0, samples=legacy.GROUP, triggers=None))
    assert current['status'] == 'WARMUP'
    pipe.recording.metadata['break_offsets'] = [10]
    assert stream.feed(pipe, dict(start_index=0, samples=pipe.hi, triggers=None)) == legacy.MISSING


def test_missing_index_does_not_guess_on_other_formats_or_continuous_data():
    pipe = legacy_pipe()
    summary = dict(start_index=0, samples=pipe.hi, triggers=None)
    pipe.recording.metadata['hardware_volts_per_div'] = [.5] * 4
    assert SampleStream(CFG).feed(pipe, summary) == legacy.MISSING
    del pipe.recording.metadata['hardware_volts_per_div']
    assert SampleStream(CFG).feed(pipe, summary, live=True) == legacy.MISSING
    x, y, _ = sweep(length=legacy.BLOCK)
    x = np.broadcast_to(x, (96, legacy.BLOCK))
    assert not legacy.matches_grid(x, x)
    assert not legacy.matches_grid(np.zeros_like(x), np.ones_like(x))
    short = np.tile(np.rint(np.linspace(-90, 90, legacy.BLOCK // 2)) * STEP, (96, 2))
    assert not legacy.matches_grid(short, short)


def test_confirm_stable_sides_without_learning_a_reference():
    dec = Decisions(CFG)
    stable = check([sweep()] * 24)
    moved = check([sweep(.32)] * 24)
    few = check([sweep()] * 12)
    split = check([sweep(-.24), sweep(.24)] * 12)
    drifting = check([sweep(x) for x in np.linspace(-.3, .3, 32)])
    windows = [stable, stable, moved, moved, few, stable, split, split, stable, stable, drifting]
    results = [dec.push(dict(r, start=i, stop=i+1)) for i, r in enumerate(windows)]
    assert [r['status'] for r in results] == [
        'WARMUP', 'OK', 'WARMUP', 'OK', 'UNKNOWN', 'WARMUP', 'WARMUP', 'NG', 'WARMUP', 'OK', 'UNKNOWN'
    ]
    assert results[1]['phase'] == 'sides_ok' and results[1]['hit'] is False
    assert dec.cycle.ref is None and dec.tracker.anchor is None
    assert dec.push(dict(stable, start=11, stop=12))['status'] == 'WARMUP'
    assert dec.push(dict(stable, start=13, stop=14))['status'] == 'WARMUP'


def test_legacy_ok_is_scoped_and_repeated_frames_do_not_vote():
    pipe = legacy_pipe(0.)
    stream = SampleStream(CFG)

    def one(start, end):
        data = dict(algorithms={})
        stream.apply(data, pipe, dict(start_index=start, samples=end-start, triggers=None), False)
        return data

    assert one(0, legacy.GROUP)['status'] == 'WARMUP'
    assert one(legacy.GROUP, legacy.GROUP + 5)['status'] == 'WARMUP'
    ok = one(legacy.GROUP + 5, pipe.hi)
    assert ok['status'] == 'OK' and ok['reason'] == 'RAW_SIDES_OK'
    assert ok['raw_check']['quality'] == 'top_clipped' and ok['raw_check']['inferred_blocks']
    assert ok['triggered_algorithms'] == []
    assert one(legacy.GROUP, pipe.hi)['status'] == 'WARMUP'


def test_legacy_sides_continue_below_rail_threshold_and_reject_wrong_gain():
    pipe = legacy_pipe(0.)
    for block in pipe.blocks(legacy.GROUP, pipe.hi):
        block[:, 1] = np.minimum(block[:, 1], 118 * STEP)
    stream = SampleStream(CFG)
    result = stream.feed(pipe, dict(start_index=0, samples=pipe.hi, triggers=None))
    assert [r['quality'] for r in stream.finished] == ['top_clipped', 'legacy_sides']
    assert result['status'] == 'OK' and result['phase'] == 'sides_ok'
    for block in pipe.blocks(legacy.GROUP, pipe.hi):
        block[:, 1] = np.floor(block[:, 1] / (2 * STEP)) * (2 * STEP)
    rejected = stream.feed(pipe, dict(start_index=0, samples=pipe.hi, triggers=None))
    assert rejected['quality'] == 'missing_index' and rejected['status'] == 'UNKNOWN'


def test_only_confirmed_sides_close_alarm_as_recovered():
    outcomes = []
    store = SimpleNamespace(enabled=True, worker=True, finish=None,
                            submit_followup=lambda fn, uid, reason, *_: outcomes.append(reason))
    capture = IncidentCapture(store)
    capture.active, capture.in_ng = 'example', True
    dec = Decisions(CFG)
    stable = check([sweep()] * 20)
    for i in range(2):
        raw = dec.push(dict(stable, start=i, stop=i + 1, mode='decide'))
        result = dict(time_s=i + 1, status=raw['status'], raw_check=raw)
        capture.observe(None, None, None, result, None, False)
        assert capture.in_ng == (i == 0)
    assert outcomes == ['recovered']
