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
