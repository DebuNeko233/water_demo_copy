"""原始波形增量提取必须与整窗同序、同值，包括稀疏窗口合并。"""
import numpy as np
import pytest

from zhuru_wave_backend.services.sample_check import metrics, sections
from zhuru_wave_backend.services.sample_check.settings import SampleSettings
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
    extract = sections.contours

    def count(*args, **kwargs):
        calls.append(1)
        return extract(*args, **kwargs)

    monkeypatch.setattr(sections, 'contours', count)
    for i, block in enumerate(blocks):
        pieces = [tuple(col[part] for col in block) for part in (slice(0, 60), slice(60, None))]
        checker._trigger(i * 160, (i + 1) * 160, i * 125, pieces)
        assert len(calls) == (i + 1) * len(cfg.sections)
    row, = checker.finished
    assert (row['start'], row['stop']) == (0, 2)
    for k in ('quality', 'n30', 'n50', 'n70', 'checks'):
        assert row[k] == baseline[k]
    checker.reset()
    assert checker.current is None and checker.pending is None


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
