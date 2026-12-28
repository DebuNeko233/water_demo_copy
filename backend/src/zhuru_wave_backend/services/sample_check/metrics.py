"""单窗只输出命中、未命中或无效。最终状态由时间确认决定。"""

import numpy as np

from ..dual_trace import classify
from ..point_tracking import baseline_span
from .central import central_cross
from .sections import extract, geometry, inner_cross, pairs_only
from .clipped import side_features, side_levels
from .shape import measurements, profile
from .shoulders import shoulder_peaks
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


def fine_gap(levels, scan_step, threshold=.0125):
    """小间距双轨需要三层同时支持，不能仅凭中层分成两组就报警。"""
    reports = []
    for pairs in levels:
        report = classify(pairs, fine_step=scan_step, fine_gap=threshold)
        if report['trace_confidence'] not in ('medium', 'high'):
            return None
        reports.append(report)
    low, half, high = reports
    if consistent(half, low) and consistent(half, high):
        return half['trace_gap']
    return None


def matched(reports):
    low, half, high = reports
    return half['trace_confidence'] in ('medium', 'high') and any(
        consistent(half, r) for r in (low, high))


def group_checks(levels, counts, reports, cfg, step, out, other_hit):
    width = float(np.percentile([p[1] for p in levels[1]], 85))
    double_hit = many_hit = False
    fine = None
    if cfg.enabled('dual'):
        half = reports[1]
        found = matched(reports)
        dual = found and half['trace_groups'] == 2
        if not found and min(counts) >= 24:
            fine = fine_gap(levels, step, cfg.fine_gap / 100)
            # 复查只覆盖原先的窄间距区间，不能绕过用户提高的常规阈值。
            if fine and fine >= .025 * width:
                fine = None
        gap = fine or (half['trace_gap'] if dual else 0)
        double_hit = cfg.report(out, 'dual', gap * 100 / width, dual or fine is not None,
                                limit=cfg.fine_gap if fine else cfg.dual)
    if cfg.enabled('multiple'):
        # 两组复核按固定标准排除多组。改变观察项的间距不能影响另一项。
        if cfg.multiple != 2.5:
            reports = [classify(p, multiple=cfg.multiple / 100) for p in levels]
        half = reports[1]
        multiple = half['trace_groups'] > 2 and matched(reports)
        gap = half['trace_gap'] if multiple else 0
        many_hit = cfg.report(out, 'multiple', gap * 100 / width, multiple)
    if fine and double_hit and not (other_hit or many_hit):
        out['fine_gap_v'] = fine
    return double_hit or many_hit


def evaluate(blocks, steps, cfg, prepared=None):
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
    out['baseline_bounds'] = baseline_span(x, y, base, height, out['adc_step'])
    if top_clipped:
        # 幅高太小，截面滞回带会落在量化噪声或饱和带内。
        if height < 16 * steps[1]:
            return dict(out, quality='clipping')
        return side_features(usable, steps, out, lo, hi, cfg)
    if height <= max(0.05, 3 * out['adc_step']) and out['spread98'] <= 2 * max(
        0.05, 3 * out['adc_step']
    ):
        return dict(out, quality='flat')
    if cfg.enabled('scan_speed'):
        out.update(rising_slopes(usable, lo, hi))
    shape = {}
    if any(cfg.enabled(k) for k in ('flank', 'depression', 'notch', 'imbalance')):
        shape = measurements(profile(x, y, base, height), cfg)
        out.update(shape)
    step = steps[0] if steps else 0.
    # 削顶在上方按整窗统一高度处理，只有常规独立触发可复用逐块交点。
    points = extract(usable, cfg) if prepared is None else prepared
    pairs = pairs_only(points)
    levels = [pairs[h] for h in cfg.core]
    section = points.get(50)
    if not cfg.enabled('inner_cross') and (not section or len(section[0]) != 4):
        section = None
    shoulder = shoulder_peaks(usable, cfg, out, section)
    flags = [shape.get('shape_hit', False), shoulder]
    if cfg.enabled('base_noise') and height > 0:
        flags.append(cfg.report(out, 'base_noise', (base - bottom) * 100 / height))
    if any(cfg.enabled(k) for k in ('center', 'symmetry', 'left_expansion', 'right_expansion')):
        flags.append(geometry(levels, cfg, lo, hi, out))
    if cfg.enabled('dispersion'):
        sides = side_levels(pairs.values(), step)
        out['side_levels'] = [v * 10 / cfg.dispersion for v in sides] if sides else None
        if sides:
            flags.append(cfg.report(out, 'dispersion', max(sides) * 10))
    flags.append(inner_cross(points, cfg, step, out))
    flags.append(central_cross(usable, cfg, out))
    # 若只开启了内弧或肩部判据，不能借无关的外轮廓数量给出正常结论。
    selected = {k for k, mode in cfg.check_modes.items() if mode == 'decide'}
    if selected and selected <= {'central_cross', 'shoulder'} and selected.isdisjoint(out.get('checks', {})):
        return dict(out, quality='few_contours')
    nested = nesting(levels, cfg)
    out.setdefault('checks', {}).update(nested.pop('checks', {}))
    out.update(nested)
    # 窗口质量与判定项分离。关闭交叉检查仍校验可比的同向宽轮廓数量。
    groups = cfg.enabled('dual') or cfg.enabled('multiple')
    if groups:
        reports = [classify(p, dual=cfg.dual / 100 if cfg.enabled('dual') else .025) for p in levels]
        counts = [r['trace_count'] for r in reports]
    else:
        counts = []
        for level in levels:
            w = np.asarray([p[1] for p in level])
            typical = np.percentile(w, 85) if len(w) else 0
            counts.append(int(np.count_nonzero((w >= .80 * typical) & (w <= 1.20 * typical))))
    out.update(zip(('n30', 'n50', 'n70'), counts))
    out['core_sections'] = cfg.core
    enough = min(counts[1], max(counts[0], counts[2])) >= 16
    if not enough and not shape.get('shape_hit') and not shoulder:
        return dict(out, quality='few_contours')
    flags.append(out['nest_hit'])
    if groups and enough:
        out['multi_hit'] = group_checks(levels, counts, reports, cfg, step, out, any(flags))
        flags.append(out['multi_hit'])
    if not any(flags) and not shape and any(cfg.decides(k) for k in ('flank', 'depression', 'notch', 'imbalance')):
        return dict(out, quality='coverage')
    # 触发稀疏且内弧太少时沿用原有的相邻整秒扩窗，不延后其他判据已命中的异常。
    if (not any(flags) and 1 < len(blocks) < 16 and cfg.decides('central_cross')
            and 0 < out.get('central_cross_candidates', 0) < 16):
        out['sparse'] = True
    return dict(out, hit=bool(any(flags)), quality='ok')


def no_merge(r):
    # 可比轮廓不足才允许扩窗。低幅度待确认时不拿下一片的波形补齐。
    return r['quality'] != 'few_contours' or r.get('height', 1.0) <= max(0.15, 3 * r.get('adc_step', 0))
