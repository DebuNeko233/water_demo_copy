"""原始波形增量提取必须与整窗同序、同值，包括稀疏窗口合并。"""
import numpy as np
import pytest

from zhuru_wave_backend.services.sample_check import metrics, sections
from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.sample_check.stability import rising_slopes
from zhuru_wave_backend.services.sample_check.stream import SampleStream, Bucket


def triangle(n=160, offset=0., clipped=False):
    x = np.linspace(-1, 1, n, dtype=np.float32)
    y = 1 - np.abs(x)
    if clipped:
        y = np.minimum(1.27, y * 2)
    return x + offset, y, np.ones(n, dtype=bool)


@pytest.mark.parametrize('cfg', [
    SampleSettings(),
    SampleSettings(sections=(25, 40, 55, 70, 75)),
    SampleSettings(check_modes={'inner_cross': 'off'}),
    SampleSettings(check_modes={'inner_cross': 'off', 'dispersion': 'off'}),
])
def test_rebase_only_eligible_triggers(cfg):
    short = triangle()
    short[2][31:] = False
    gate = triangle()
    gate[2][:] = False
    chunks = [[triangle(100), short, gate, triangle(205)], [short, triangle(340, .2), triangle(112)]]
    left, right = sections.TriggerSections(cfg), sections.TriggerSections(cfg)
    for current, blocks in zip((left, right), chunks):
        for axes in blocks:
            current.add(axes)
        assert current.points == sections.extract(blocks, cfg)
    left.merge(right)
    expected = sections.extract(chunks[0] + chunks[1], cfg)
    assert expected[cfg.core[1]] and left.points == expected
    assert left.length == 100 + 205 + 340 + 112


def test_merge_consumes_each_completed_trigger_once(monkeypatch):
    cfg = SampleSettings()
    checker = SampleStream(cfg)
    checker.steps = None
    blocks = [triangle(160, i % 2 * .1) for i in range(17)]
    baseline = metrics.evaluate(blocks[:16], None, cfg)
    calls = []
    extract = sections.contour_levels

    def count(*args, **kwargs):
        rows = extract(*args, **kwargs)
        assert len(rows) == len(cfg.sections)
        calls.append(1)
        return rows

    monkeypatch.setattr(sections, 'contour_levels', count)
    for i, block in enumerate(blocks):
        pieces = [tuple(col[part] for col in block) for part in (slice(0, 60), slice(60, None))]
        checker._trigger(i * 160, (i + 1) * 160, i * 125, pieces)
        assert len(calls) == i + 1
    row, = checker.finished
    assert (row['start'], row['stop']) == (0, 2)
    for k in ('quality', 'n30', 'n50', 'n70', 'checks'):
        assert row[k] == baseline[k]
    checker.reset()
    assert checker.current is None and checker.pending is None


@pytest.mark.parametrize('bounds', [False, True])
def test_batched_levels_do_not_pair_edges_across_height_gate_or_trigger(bounds):
    cfg = SampleSettings(check_modes={'inner_cross': 'decide' if bounds else 'off'})
    x, y, valid = [np.tile(v, 6) for v in triangle()]
    # 首尾半弧、内部消隐和触发断点不应在批量计算时拼成完整扫描。
    valid[:80] = valid[-80:] = False
    valid[360:440] = False
    start = 4 * 160 + 80
    triggers = np.array([[0, start], [start, len(x) - start]], dtype=np.uint64)
    actual = sections.extract([(x, y, valid)], cfg, triggers=triggers)
    for height, rows in actual.items():
        assert rows == sections.contours(x, y, valid, triggers=triggers, fraction=height/100, bounds=bounds)
    assert len(actual[50]) == 2


def test_scan_speed_ignores_gaps_and_backsteps_and_includes_final_sample():
    x = np.tile(np.arange(74, dtype=float), 10)
    valid = np.ones_like(x, dtype=bool)
    valid[31:50] = False
    x[74 + 50] = 33
    assert rising_slopes([(x, x, valid)], 0., 100.) == {'sweep_count': 8, 'slope': 1.0}


@pytest.mark.parametrize('heights', [(30, 50, 70), (20, 35, 50, 65, 80)])
def test_inner_cross_counts_each_eligible_trace_once_per_side(heights):
    cfg = SampleSettings(sections=heights, check_modes={'inner_cross': 'decide'})
    points = {}
    for h in heights:
        # 前四条左边缘分两组反序，第五条不变，第六条缺层，外轮廓仅用于确定宽度。
        change = np.sign(h - 50) * .05
        widths = [.6 + change] * 2 + [.6 - change] * 2 + [.42, .6] + [1.] * 10
        points[h] = [(.3 - w/2, w, i*30, i*30+20) for i, w in enumerate(widths)
                     if i != 5 or h == 50]
    out = {}
    assert sections.inner_cross(points, cfg, 0., out)
    assert out['cross_levels'] == [80 / cfg.cross_share, 0.]


@pytest.mark.parametrize('clipped', [False, True])
def test_cached_window_matches_batch_and_clipped_bounds(clipped):
    cfg = SampleSettings()
    window = Bucket(0, 0, sections=sections.TriggerSections(cfg))
    for i in range(20):
        window.add(triangle(offset=.12 * (i % 2), clipped=clipped), (i+1)*160, i*50)
    expected = metrics.evaluate(window.axes, (.01, .01), cfg)
    assert (expected['quality'] == 'top_clipped') == clipped
    assert window.check(cfg, (.01, .01), 1) == expected


def test_capped_cache_falls_back_without_truncating_samples(monkeypatch):
    cfg = SampleSettings()
    window = Bucket(0, 0, sections=sections.TriggerSections(cfg))
    monkeypatch.setattr(sections, 'MAX_CACHED_POINTS', 1)
    for i in range(20):
        window.add(triangle(), (i+1)*160, i*50)
    assert window.sections.points is None and len(window.axes) == 20
    assert window.check(cfg, None, 1) == metrics.evaluate(window.axes, None, cfg)


def test_nonfinite_and_oversized_inputs_skip_preparation(monkeypatch):
    cfg = SampleSettings()
    bad = triangle()
    bad[1][1] = np.nan
    window = Bucket(0, 0, sections=sections.TriggerSections(cfg))
    window.add(bad, 160, 0)
    assert window.sections.points is None
    assert window.check(cfg, None, .2)['quality'] == 'nonfinite'
    monkeypatch.setattr(sections, 'MAX_PREPARE_SAMPLES', 100)
    prepared = sections.TriggerSections(cfg)
    prepared.add(triangle())
    assert prepared.points is None


def test_merge_exceeding_budget_uses_full_window(monkeypatch):
    cfg = SampleSettings()
    left, right = [Bucket(i, 1600*i, sections=sections.TriggerSections(cfg)) for i in range(2)]
    for window in (left, right):
        for j in range(10):
            window.add(triangle(), window.first + (j+1)*160, window.start*1000 + j*100)
    total = sum(map(len, left.sections.points.values()))
    assert total > 0
    monkeypatch.setattr(sections, 'MAX_CACHED_POINTS', total)
    left.sections.merge(right.sections)
    left.axes.extend(right.axes)
    left.times.extend(right.times)
    assert left.sections.points is None
    assert left.check(cfg, None, 2) == metrics.evaluate(left.axes, None, cfg)
