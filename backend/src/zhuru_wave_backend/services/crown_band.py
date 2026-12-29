"""从门控后的 SCAN / BEAM 点估计区域 5、6 共用的水平中线和半高。"""
import numpy as np

# 点带跨越多层时限制半高，给下方四个区域保留侧边。
MAX_CROWN_HALF = .30


def crown_band(x, y, left, right, base, plateau, peak):
    height = float(plateau - base)
    if height <= 0 or right <= left:
        return None
    # 只看中间 30% 的扫描宽度。将左右各分六列，分别取高位点带中位数，
    # 避免把内弧、肩部尖角或某一侧密集的重复扫描当成顶部中线。
    u = (x - (left + right) / 2) / (right - left)
    keep = (np.abs(u) < .15) & (y > base + .70 * height)
    bins = np.floor((u[keep] + .15) * 40).astype(int)
    values = y[keep]
    halves = ([], [])
    for i in range(12):
        column = values[bins == i]
        if column.size >= 4:
            halves[i // 6].append(float(np.median(column)))
    if min(map(len, halves)) < 3:
        return None
    # 左右等权，倾斜时水平线位于两侧之间。峰值仅影响半高，不能拖动中线。
    center = float((np.median(halves[0]) + np.median(halves[1])) / 2)
    span = center - float(base)
    spread = float(np.percentile(np.abs(np.array(halves[0] + halves[1]) - center), 90))
    half = max(.045 * span, spread + .025 * span, float(peak) - center + .012 * span)
    return center, min(half, MAX_CROWN_HALF * span)


def shoulder_bounds(x, y, left, right, base, center):
    """在半高外轮廓到平台之间找两肩。返回 SCAN 两端和较低肩部的 BEAM 下界。"""
    axis = (left + right) / 2
    span = right - left
    height = center - base
    if span <= 0 or height <= 0:
        return None
    level = (y - base) / height
    sides = (level >= .45) & (level <= .60)
    ends = []
    bottom = center
    for sign in (-1, 1):
        distance = sign * (x - axis)
        # 半高处外轮廓给出本侧宽度，内弧和单个远点不应改变肩部位置。
        flank = distance[sides & (distance > 0) & (distance <= span / 2)]
        if flank.size < 8:
            return None
        radius = float(np.percentile(flank, 96))
        if radius < .12 * span:
            return None
        # 平台向陡边过渡时，较低一肩也必须在顶框内。用上包络排除内部低矮曲线。
        turn = y[(distance >= .76 * radius) & (distance <= .84 * radius)]
        if turn.size < 6:
            return None
        shoulder = float(np.percentile(turn, 94))
        if shoulder < base + .60 * height:
            return None
        bottom = min(bottom, shoulder - .05 * height)
        # 额外覆盖近乎垂直的方肩。高点必须有多个样点支持。
        high = distance[(level >= .75) & (distance > 0) & (distance <= span / 2)]
        if high.size < 6:
            return None
        supported = min(float(np.percentile(high, 99)), float(np.partition(high, -3)[-3]))
        edge = max(.92 * radius, supported)
        ends.append(float(axis + sign * min(span / 2, edge + .025 * span)))
    return ends[0], ends[1], float(bottom)
