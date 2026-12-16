"""定位屏幕波形。标定时建议七区，运行时只调整当前帧，不覆盖标定。"""
from dataclasses import asdict, replace

import numpy as np


def _baseline_band(height):
    # 采集端显示比例可能使相邻电压档位相隔 12 px（480 行画面）。
    return max(4, height // 40)


def locate_trace(mask):
    """使用两端的平直段和中央上包络，避免单点极值决定整个标定框。"""
    height, width = mask.shape
    columns = np.flatnonzero(mask.any(axis=0))
    if columns.size < max(32, width // 6):
        return None
    left, right = np.percentile(columns, [1, 99]).round().astype(int)
    span = int(right - left + 1)
    if span < 40 or columns.size < span * .45:
        return None
    band = mask[:, left:right+1]
    occupied = band.any(axis=0)
    lower = height - 1 - band[::-1].argmax(axis=0)
    upper = band.argmax(axis=0)
    ends = max(4, span // 8)
    sides = [lower[:ends][occupied[:ends]], lower[-ends:][occupied[-ends:]]]
    if any(len(side) < ends * .45 for side in sides):
        return None
    base = int(round(np.median(np.concatenate(sides))))
    tolerance = _baseline_band(height)
    if any(np.mean(abs(side - base) <= tolerance) < .65 for side in sides):
        return None
    middle = slice(span * 3 // 10, span * 7 // 10)
    peaks = upper[middle][occupied[middle]]
    if len(peaks) < span * .18:
        return None
    top = int(round(np.median(peaks)))
    if top < 2 or base >= height - 2 or base - top < max(24, height // 12):
        return None
    # 两条孤立水平线或只有基线时，不能凭一个高度差生成参考。
    body = band[top+2:base-2]
    if body.any(axis=1).mean() < .35 or body.mean() > .9:
        return None
    return top, base, int(left), int(right)


def suggest_calibration(mask):
    from .waveform_detection import BaselineROI, WaveLayout

    bounds = locate_trace(mask)
    if bounds is None:
        return None
    top, base, left, right = bounds
    height, width = mask.shape
    center = (left + right + 1) // 2
    span = right - left + 1
    margin = max(3, height // 120)
    # 7 号框留在正常基线下，给噪声留少量余量。
    # 实测离散电压档位之间有空行，避免把第二条较淡的基线留在禁区内。
    tail = mask[base:base+_baseline_band(height)+1, left:right+1]
    occupied = np.flatnonzero(tail.any(axis=1))
    start = base + (int(occupied[-1]) if occupied.size else 0) + margin
    gap = max(8, round((base - top) * .08))
    bottom = base - gap
    pad = max(5, round((base - top) * .045))
    y0, split = max(0, top - pad), top + pad + 1
    if start + 8 > height or split - y0 < 8 or bottom - split < 8:
        return None

    def half_width(rows, percentile):
        occupied = rows.any(axis=1)
        if not occupied.any():
            return 0
        first = rows.argmax(axis=1)
        last = width - rows[:, ::-1].argmax(axis=1)
        return int(np.ceil(np.percentile(np.maximum(center-first, last-center)[occupied], percentile)))

    inner = half_width(mask[split:bottom], 95) + 2*margin
    outer = min(center, width-center, max(span//2 + 2*margin, inner + max(8, span//10)))
    crown = min(inner, half_width(mask[y0:split], 90) + margin)
    if inner < 8 or outer < inner + 8 or crown < 8:
        return None
    roi = BaselineROI(center-outer, start, 2*outer, min(height-start, max(8, height//22)))
    if mask[start:start+roi.height, roi.x:roi.x+roi.width].any():
        return None
    layout = WaveLayout(width, height, center, y0, split, bottom, outer, inner, crown, roi)
    return {'layout': asdict(layout), 'height_anchor': [top, base]}


def follow_height(layout, anchor, bounds):
    """保留手调偏移、横向边界和区域7。绝不将当前帧写入参考。"""
    if bounds is None:
        return None
    top, base = bounds[:2]
    ref_top, ref_base = anchor
    ratio = (base - top) / (ref_base - ref_top)
    if ratio < .3:
        return None
    # 过滤量化误差引起的一两行波动，越界判定仍使用实测基线。
    if abs(top - ref_top) <= 2:
        top = ref_top
    if abs(base - ref_base) <= 2:
        base = ref_base
    # 顶框保留像素厚度，避免局部形变被纵向压缩抵消。
    y0 = layout.top_y + top - ref_top
    split = layout.split_y + top - ref_top
    bottom = base - round((ref_base - layout.bottom_y) * (base - top) / (ref_base - ref_top))
    if y0 < 0 or bottom > layout.height or split + 8 > bottom:
        return None
    return replace(layout, top_y=y0, split_y=split, bottom_y=bottom)


def align_trace(layout, anchor, mask, center_anchor=None):
    """只在两端和主体各高度的中线一致时平移。扩展宽度和区域7不跟随。"""
    if anchor is None or mask is None:
        return None, None
    bounds = locate_trace(mask)
    tracked = follow_height(layout, anchor, bounds)
    if tracked is None:
        return bounds, None
    top, base, left, right = bounds
    center = (left + right + 1) // 2
    threshold = max(8, round(layout.width * .015))
    shift = center - (center_anchor if center_anchor is not None else layout.center_x)
    target = layout.center_x + shift
    if abs(shift) < threshold or min(target, layout.width - target) < layout.outer_half_width:
        return bounds, tracked

    # 一侧外扩会拉偏整幅包围框。要求中间三段都能提供独立的平移证据。
    inset = (base - top) // 5
    tolerance = max(3, round(layout.width * .008))
    for strip in np.array_split(mask[top + inset:base - inset], 3):
        rows = strip[strip.any(axis=1)]
        if len(rows) < max(2, len(strip) * .3):
            return bounds, tracked
        midpoints = (rows.argmax(axis=1) + layout.width - rows[:, ::-1].argmax(axis=1)) / 2
        if np.mean(np.abs(midpoints - center) <= tolerance) < .65:
            return bounds, tracked
    return bounds, replace(tracked, center_x=target)


def active_geometry(tracked):
    if tracked is None:
        return {'active_rows': None, 'active_center_x': None}
    return {'active_layout': asdict(tracked),
            'active_rows': [tracked.top_y, tracked.split_y, tracked.bottom_y],
            'active_center_x': tracked.center_x}
