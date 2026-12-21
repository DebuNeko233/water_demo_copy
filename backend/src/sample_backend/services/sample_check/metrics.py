"""单窗只输出命中、未命中或无效。最终状态由时间确认决定。"""

import numpy as np

from ..dual_trace import classify, contours
from .clipped import side_features, side_levels
from .shape import measurements, profile
from .stability import nesting, rising_slopes


def consistent(ref, other):
    if (
        ref['trace_state'] != 'candidate'
        or other['trace_state'] != 'candidate'
        or ref['trace_groups'] != other['trace_groups']
    ):
        return False
    gaps = np.array(ref['trace_gaps'])
    offset = np.abs(np.subtract(other['trace_centers'], ref['trace_centers']))
    return bool(
        np.all(np.abs(other['trace_gaps'] - gaps) <= 0.20 * gaps)
        and np.max(offset) <= 0.25 * np.min(gaps)
    )


def fine_gap(levels, scan_step):
    """小间距双轨需要三层同时支持，不能仅凭中层分成两组就报警。"""
    reports = []
    for pairs in levels:
        report = classify(pairs, fine_step=scan_step)
        if report['trace_confidence'] not in ('medium', 'high'):
            return None
        reports.append(report)
    low, half, high = reports
    if consistent(half, low) and consistent(half, high):
        return half['trace_gap']
    return None


def evaluate(blocks, steps, cfg):
    """每块是独立触发，或已验证的连续采样段。门控沿用数据层。"""
    out = {'hit': None, 'quality': 'invalid'}
    usable = [(x, y, v) for x, y, v in blocks if v.any()]
    if any(not np.isfinite(x).all() or not np.isfinite(y).all() for x, y, _ in blocks):
        return dict(out, quality='nonfinite')
    if not usable:
        return dict(out, quality='gate')
    x = np.concatenate([a[v] for a, b, v in usable])
    y = np.concatenate([b[v] for a, b, v in usable])
    if len(x) < 320:
        return dict(out, quality='few_points')
    top_clipped = False
    if steps is not None:
        for name, values, step in zip(('scan', 'beam'), (x, y), steps):
            lower = float(np.mean(values <= -127.5 * step))
            upper = float(np.mean(values >= 126.5 * step))
            out[name + '_rail'] = lower + upper
            if lower + upper >= 0.01:
                if name == 'scan' or upper < 0.01 or lower >= 0.01:
                    return dict(out, quality='clipping')
                top_clipped = True
    bottom, base, median, top, peak = np.percentile(y, [1, 5, 50, 95, 99])
    height = float(top - base)
    out['height'] = height
    lo, hi = np.percentile(x, [1, 99])
    span = float(hi - lo)
    if span <= (8 * steps[0] if steps else 0.05):
        return dict(out, quality='scan')
    out.update(
        scan_span=span,
        base=float(base),
        median=float(median),
        spread98=float(peak - bottom),
        adc_step=steps[1] if steps else 0.0,
    )
    if top_clipped:
        # 幅高太小，截面滞回带会落在量化噪声或饱和带内。
        if height < 16 * steps[1]:
            return dict(out, quality='clipping')
        return side_features(usable, steps, out, lo, hi)
    if height <= max(0.05, 3 * out['adc_step']) and out['spread98'] <= 2 * max(
        0.05, 3 * out['adc_step']
    ):
        return dict(out, quality='flat')
    out.update(rising_slopes(usable, lo, hi))
    shape = measurements(profile(x, y, base, height), cfg)
    if shape:
        out.update(shape)
    levels = []
    for fraction in (0.3, 0.5, 0.7):
        pairs = []
        for a, b, v in usable:
            pairs.extend(contours(a, b, v, fraction=fraction))
        levels.append(pairs)
    out['side_levels'] = side_levels(levels, steps[0] if steps else 0.0)
    if shape and shape['shape_hit']:
        return dict(out, hit=True, quality='ok')
    reports = [classify(pairs) for pairs in levels]
    out.update(nesting(levels, cfg))
    low, half, high = reports
    out.update({k: r['trace_count'] for k, r in zip(('n30', 'n50', 'n70'), reports)})
    if out['nest_hit'] and min(out['n50'], max(out['n30'], out['n70'])) >= 16:
        return dict(out, hit=True, quality='ok')
    if min(out['n50'], max(out['n30'], out['n70'])) < 16:
        return dict(out, quality='few_contours')
    hit = half['trace_confidence'] in ('medium', 'high') and any(
        consistent(half, r) for r in (low, high)
    )
    if not hit and min(out['n30'], out['n50'], out['n70']) >= 24:
        gap = fine_gap(levels, steps[0] if steps else 0.0)
        if gap is not None:
            out['fine_gap_v'] = gap
            hit = True
    out['multi_hit'] = bool(hit)
    if not hit and not shape:
        return dict(out, quality='coverage')
    return dict(out, hit=bool(hit), quality='ok')


def no_merge(r):
    # 可比轮廓不足才允许扩窗。低幅度待确认时不拿下一片的波形补齐。
    return r['quality'] != 'few_contours' or r.get('height', 1.0) <= max(0.15, 3 * r.get('adc_step', 0))
