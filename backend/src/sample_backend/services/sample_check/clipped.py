"""用可见的两侧交点复核削顶和已验证块边界的旧录制，不估计真实峰高。"""

import numpy as np

from ..dual_trace import contours

# 只有三个截面都能稳定测量时，才允许给出侧边正常结论。
SIDE_LIMIT = 0.10
MIN_CONTOURS = 16
SIDE_QUALITIES = ('top_clipped', 'legacy_sides')


def side_levels(levels, scan_step):
    """区域 3、4 的显示值。每层只比较宽度相近的外轨，不参与命中和确认。"""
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


def side_section(pairs, scan_step):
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
    if n >= MIN_CONTOURS and spread < SIDE_LIMIT:
        # 中心集中只描述窗内情况，保留两侧交点以检查相邻窗之间的整体移动或变宽。
        bounds = (float(np.median(c - w / 2)), float(np.median(c + w / 2)))
        return n, spread, False, bounds
    # 轮廓少时只保留大幅、重复出现的左右分离，不能因降低采样密度而放松幅度要求。
    if gap < max(4 * scan_step, (SIDE_LIMIT if n >= MIN_CONTOURS else 0.20) * wide):
        return n, spread, False, None
    left, right = c <= lo + 0.25 * gap, c >= hi - 0.25 * gap
    sides = left[left | right]
    stable = min(left.sum(), right.sum()) >= 3 and np.count_nonzero(sides[1:] != sides[:-1]) >= 4
    return n, spread, bool(stable), None


def outer_blocks(x, y, valid, triggers, lo, hi, out):
    """检查门控后的高位信号是否多次到达扫幅两端。"""
    if len(triggers) < 8 or valid.all():
        return False
    high = valid & (y > out['base'] + 0.5 * out['height'])
    margin = 0.075 * (hi - lo)
    starts = triggers[:, 0].astype(np.intp)
    used = np.zeros(len(starts), dtype=bool)
    for side, mask in (('left', x < lo + margin), ('right', x > hi - margin)):
        counts = np.add.reduceat(high & mask, starts)
        used |= counts >= 8
        out[side + '_blocks'] = int(np.count_nonzero(counts >= 8))
    support = min(out['left_blocks'], out['right_blocks'])
    # 极稀时两侧仍要分别出现，且至少三个不同块支持。最终仍需独立第二窗确认。
    if len(triggers) < 16:
        return support >= 1 and int(np.count_nonzero(used)) >= 3
    return support >= max(2, 0.08 * len(triggers))


def side_features(blocks, steps, out, lo, hi, *, quality='top_clipped'):
    # 统一截面高度，避免单块只含半个扫描时，在局部幅高上错误地求交点。
    # 拼数组仅为向量化；contours 用起止索引排除跨触发的候选。
    x, y, valid = (np.concatenate(parts) for parts in zip(*blocks))
    sizes = np.array([len(a) for a, _, _ in blocks], dtype='uint64')
    triggers = np.column_stack((np.cumsum(sizes) - sizes, sizes))
    sections, bounds, levels = [], [], []
    for level in (30, 50, 70):
        pairs = contours(x, y, valid, triggers=triggers, fraction=level / 100)
        levels.append(pairs)
        n, spread, hit, edges = side_section(pairs, steps[0])
        if edges is not None:
            bounds.append(edges)
        out[f'n{level}'] = n
        out[f'center_spread{level}'] = spread
        sections.append(hit)
    out['side_levels'] = side_levels(levels, steps[0])
    # 常规半高 + 另一高度。小样本必须三个截面均复现大幅摆动。
    normal_size = min(out['n50'], max(out['n30'], out['n70'])) >= MIN_CONTOURS
    if normal_size:
        hit = sections[1] and any(
            sections[i] and out[f'n{level}'] >= MIN_CONTOURS for i, level in ((0, 30), (2, 70))
        )
    else:
        hit = all(sections) and min(out[f'center_spread{k}'] for k in (30, 50, 70)) >= 0.20
    # 无 TTL 时回扫也可能经过两端，不能只凭单侧散点补判。
    expanded = outer_blocks(x, y, valid, triggers, lo, hi, out)
    outer = not normal_size and expanded
    # 外扩补判只针对稀疏窗。密集窗的外扩迹象可以阻止判正常，不额外触发 NG。
    if len(bounds) == 3 and not expanded:
        out['side_bounds'] = bounds
    enough = min(out['n30'], out['n50'], out['n70']) >= MIN_CONTOURS
    return dict(
        out, quality=quality, hit=True if hit or outer else None,
        center_hit=hit, outer_hit=outer, sparse=not (enough or hit or outer),
    )


def confirm_sides(row, previous):
    """旧录制和带时间索引的触发共用同一规则，只比较两个相邻且不重叠的窗。"""
    if row['quality'] not in SIDE_QUALITIES:
        return row
    hit = row.get('hit') is True and (row.get('center_hit') or row.get('outer_hit'))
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
