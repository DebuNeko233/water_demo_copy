"""正向削顶只保留可见侧边的异常证据，绝不用平台估计真实峰高。"""

import numpy as np

from ..dual_trace import contours


def side_section(pairs, scan_step):
    """宽轮廓中心的稳健跨度，剔除窄内轨、孤点和单向移动。"""
    if not pairs:
        return 0, None, False
    c, w = np.asarray(pairs, dtype=float).T
    wide = np.percentile(w, 85)
    c = c[(w >= 0.65 * wide) & (w <= 1.35 * wide)]
    n = len(c)
    if n < 8 or wide < 12 * scan_step:
        return n, None, False
    lo, hi = np.percentile(c, [10, 90])
    gap = hi - lo
    spread = float(gap / wide)
    # 轮廓少时只保留大幅、重复出现的左右分离，不能因降低采样密度而放松幅度要求。
    if gap < max(4 * scan_step, (0.10 if n >= 16 else 0.20) * wide):
        return n, spread, False
    left, right = c <= lo + 0.25 * gap, c >= hi - 0.25 * gap
    sides = left[left | right]
    stable = min(left.sum(), right.sum()) >= 3 and np.count_nonzero(sides[1:] != sides[:-1]) >= 4
    return n, spread, bool(stable)


def outer_blocks(x, y, valid, triggers, lo, hi, out):
    """只有局部侧边时，检查门控后的高位信号是否多次到达扫幅两端。"""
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


def clipped_features(blocks, steps, out, lo, hi):
    # 统一截面高度，避免单块只含半个扫描时，在局部幅高上错误地求交点。
    # 拼数组仅为向量化；contours 用起止索引排除跨触发的候选。
    x, y, valid = (np.concatenate(parts) for parts in zip(*blocks))
    sizes = np.array([len(a) for a, _, _ in blocks], dtype='uint64')
    triggers = np.column_stack((np.cumsum(sizes) - sizes, sizes))
    sections = []
    for level in (30, 50, 70):
        pairs = contours(x, y, valid, triggers=triggers, fraction=level / 100)
        n, spread, hit = side_section(pairs, steps[0])
        out[f'n{level}'] = n
        out[f'center_spread{level}'] = spread
        sections.append(hit)
    # 常规半高 + 另一高度。小样本必须三个截面均复现大幅摆动。
    normal_size = min(out['n50'], max(out['n30'], out['n70'])) >= 16
    if normal_size:
        hit = sections[1] and any(sections[i] and out[f'n{level}'] >= 16 for i, level in ((0, 30), (2, 70)))
    else:
        hit = all(sections) and min(out[f'center_spread{k}'] for k in (30, 50, 70)) >= 0.20
    # 无 TTL 时回扫也可能经过两端，不能只凭单侧散点补判。
    outer = not normal_size and outer_blocks(x, y, valid, triggers, lo, hi, out)
    return dict(
        out, quality='top_clipped', hit=True if hit or outer else None,
        center_hit=hit, outer_hit=outer, sparse=not (normal_size or hit or outer),
    )
