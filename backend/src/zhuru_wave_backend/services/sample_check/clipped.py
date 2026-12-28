"""用可见的两侧交点复核削顶和已验证块边界的旧录制，不估计真实峰高。"""

import numpy as np

from ..point_tracking import center_offset
from .sections import extract, inner_cross, pairs_only

# 只有三个截面都能稳定测量时，才允许给出侧边正常结论。
SIDE_LIMIT = 0.10
MIN_CONTOURS = 16
SIDE_QUALITIES = ('top_clipped', 'legacy_sides')


def side_levels(levels, scan_step):
    """区域 3、4 的显示值。每层只比较宽度相近的外轨，按默认离散度限值归一化。"""
    spreads = []
    for pairs in levels:
        if len(pairs) < 8:
            continue
        center, width = np.asarray(pairs, dtype=float).T
        wide = np.percentile(width, 85)
        if not np.isfinite(wide) or wide <= 0 or wide < 12 * scan_step:
            continue
        # 内轨自然收放会拉大跨度。稀疏窗最多放宽到 ±20%，仍须有八条可比轮廓。
        keep = (width >= 0.90 * wide) & (width <= 1.10 * wide)
        if keep.sum() < 8:
            keep = (width >= 0.80 * wide) & (width <= 1.20 * wide)
        if keep.sum() < 8:
            continue
        c, half = center[keep], width[keep] / 2
        edges = np.column_stack((c - half, c + half))
        lo, hi = np.percentile(edges, [10, 90], axis=0, method='nearest')
        if np.isfinite([lo, hi]).all():
            spreads.append((hi - lo) / (wide * SIDE_LIMIT))
    return np.median(spreads, axis=0).tolist() if len(spreads) >= 2 else None


def side_section(pairs, scan_step, limit=SIDE_LIMIT):
    """宽轮廓中心的稳健跨度，剔除窄内轨、孤点和单向移动。"""
    if not pairs:
        return 0, None, False, None
    c, w = np.asarray(pairs, dtype=float).T
    wide = np.percentile(w, 85)
    keep = (w >= 0.65 * wide) & (w <= 1.35 * wide)
    c, w = c[keep], w[keep]
    n = len(c)
    if n < 8 or wide < 12 * scan_step:
        return n, None, False, None
    lo, hi = np.percentile(c, [10, 90])
    gap = hi - lo
    spread = float(gap / wide)
    if n >= MIN_CONTOURS and spread < limit:
        # 中心集中只描述窗内情况，保留两侧交点以检查相邻窗之间的整体移动或变宽。
        bounds = (float(np.median(c - w / 2)), float(np.median(c + w / 2)))
        return n, spread, False, bounds
    # 轮廓少时只保留大幅、重复出现的左右分离，不能因降低采样密度而放松幅度要求。
    if gap < max(4 * scan_step, (limit if n >= MIN_CONTOURS else 2 * limit) * wide):
        return n, spread, False, None
    left, right = c <= lo + 0.25 * gap, c >= hi - 0.25 * gap
    sides = left[left | right]
    stable = min(left.sum(), right.sum()) >= 3 and np.count_nonzero(sides[1:] != sides[:-1]) >= 4
    return n, spread, bool(stable), None


def outer_blocks(x, y, valid, triggers, lo, hi, out, cfg):
    """检查门控后的高位信号是否多次到达扫幅两端。"""
    if len(triggers) < 8 or valid.all():
        return False
    high = valid & (y > out['base'] + 0.5 * out['height'])
    starts = triggers[:, 0].astype(np.intp)
    used = np.zeros(len(starts), dtype=bool)
    votes = []
    for side, sign in (('left', -1), ('right', 1)):
        key = side + '_expansion'
        if not cfg.enabled(key):
            continue
        extent = sign * (x - (hi + lo) / 2) / (hi - lo) * 100
        counts = np.add.reduceat(high & (extent > getattr(cfg, key)), starts)
        support = int(np.count_nonzero(counts >= 8))
        out[side + '_blocks'] = support
        if cfg.decides(key):
            used |= counts >= 8
        limit = 1 if len(starts) < 16 else max(2, .08 * len(starts))
        votes.append(cfg.report(out, key, support, limit=limit))
    if not votes:
        return False
    active = sum(cfg.decides(s + '_expansion') for s in ('left', 'right'))
    # 双侧均开启时保留旧规则；单侧判定时需要独立的重复块。
    if active == 1:
        return any(votes) and int(used.sum()) >= 3
    return all(votes) and (len(starts) >= 16 or int(used.sum()) >= 3)


def side_features(blocks, steps, out, lo, hi, cfg, *, quality='top_clipped'):
    # 统一截面高度，避免单块只含半个扫描时，在局部幅高上错误地求交点。
    # 拼数组仅为向量化；contours 用起止索引排除跨触发的候选。
    x, y, valid = (np.concatenate(parts) for parts in zip(*blocks))
    sizes = np.array([len(a) for a, _, _ in blocks], dtype='uint64')
    triggers = np.column_stack((np.cumsum(sizes) - sizes, sizes))
    points = extract([(x, y, valid)], cfg, triggers=triggers)
    levels = pairs_only(points)
    sections, bounds = [], []
    out['checks'] = {}
    out['core_sections'] = cfg.core
    center_limit = cfg.center / 100 if cfg.decides('center') else SIDE_LIMIT
    for level, height in zip((30, 50, 70), cfg.core):
        n, spread, hit, edges = side_section(levels[height], steps[0], cfg.center / 100)
        if center_limit != cfg.center / 100:
            # 旁路读数使用自定义阈值，证据质量仍用固定限值。
            edges = side_section(levels[height], steps[0], center_limit)[3]
        if edges is not None:
            bounds.append(edges)
        out[f'n{level}'] = n
        out[f'center_spread{level}'] = spread
        sections.append(hit)
    extra = inner_cross(points, cfg, steps[0], out)
    if cfg.enabled('dispersion'):
        sides = side_levels(levels.values(), steps[0])
        out['side_levels'] = [v * 10 / cfg.dispersion for v in sides] if sides else None
        if sides:
            extra = cfg.report(out, 'dispersion', max(sides) * 10) or extra
    # 常规半高 + 另一高度。小样本必须三个截面均复现大幅摆动。
    normal_size = min(out['n50'], max(out['n30'], out['n70'])) >= MIN_CONTOURS
    if normal_size:
        hit = sections[1] and any(
            sections[i] and out[f'n{level}'] >= MIN_CONTOURS for i, level in ((0, 30), (2, 70))
        )
    else:
        hit = all(sections) and min(out[f'center_spread{k}'] for k in (30, 50, 70)) >= 2 * cfg.center / 100
    # 无 TTL 时回扫也可能经过两端，不能只凭单侧散点补判。
    if out['center_spread50'] is not None:
        # 整体偏移和双侧来回分离是两类证据。保留旧分离检测的多层确认。
        shift = center_offset([(a + b) / 2 for a, b in bounds], out.get('baseline_bounds'))
        if shift is not None and cfg.enabled('center'):
            out['center_offset_pct'] = shift
        hit = cfg.report(out, 'center', max(out['center_spread50'] * 100, abs(shift or 0.)),
                         hit or (shift is not None and abs(shift) >= cfg.center))
    expanded = outer_blocks(x, y, valid, triggers, lo, hi, out, cfg)
    outer = not normal_size and expanded
    # 外扩补判只针对稀疏窗。密集窗的外扩迹象可以阻止判正常，不额外触发 NG。
    measured = any(v['mode'] == 'decide' for v in out.get('checks', {}).values())
    if measured and len(bounds) == 3 and not expanded:
        out['side_bounds'] = bounds
    enough = min(out['n30'], out['n50'], out['n70']) >= MIN_CONTOURS
    return dict(
        out, quality=quality, hit=True if hit or outer or extra else None,
        center_hit=hit, outer_hit=outer, side_hit=extra, sparse=not (enough or hit or outer or extra),
    )


def confirm_sides(row, previous):
    """旧录制和带时间索引的触发共用同一规则，只比较两个相邻且不重叠的窗。"""
    if row['quality'] not in SIDE_QUALITIES:
        return row
    hit = row.get('hit') is True and (row.get('center_hit') or row.get('outer_hit') or row.get('side_hit'))
    bounds = row.get('side_bounds')
    if not hit and (not bounds or len(bounds) != 3 or row.get('sparse')):
        return dict(row, status='UNKNOWN', phase='invalid', hit=None)
    adjacent = (
        previous is not None and previous['quality'] in SIDE_QUALITIES
        and ('first_sample' in row or 'start' in row)
        and previous.get('stop') == row.get('start')
        and previous.get('end_sample') == row.get('first_sample')
    )
    if adjacent and hit and previous.get('hit') is True:
        return dict(row, status='NG', phase='measuring')
    if adjacent and not hit and previous.get('hit') is False:
        # 每一层两侧的位移都应小于两窗中较小宽度的 10%。
        if all(
            max(abs(a - c), abs(b - d)) < SIDE_LIMIT * min(b - a, d - c)
            for (a, b), (c, d) in zip(previous['side_bounds'], bounds, strict=True)
        ):
            return dict(row, status='OK', phase='sides_ok', hit=False)
    return dict(row, status='WARMUP', phase='confirming', hit=bool(hit))
