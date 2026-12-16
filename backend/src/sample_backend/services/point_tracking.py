"""从门控后的同步电压对定位七区。显示抽稀、插值和像素膨胀均不参与。"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .waveform_detection import WaveLayout


class PointWindow:
    """复用投影时已经读取的原始块，不为跟踪反复读取整段录制。"""
    budget = 24576

    def __init__(self):
        self.blocks = deque()
        self.stride = 1
        self.last = None
        self.received = deque()

    def trigger(self, first, received, duration):
        # 触发之间不连点。只合并短时间内的电压分布，单次触发可能只扫过一侧。
        while self.blocks and (self.received[0] < received-duration
                               or len(self.blocks) >= 128
                               or first-self.blocks[0][0][0] >= self.budget):
            self.received.popleft()
            self.blocks.popleft()
        self.last = None

    def begin(self, first, stop, *, reset):
        stride = max(1, (stop - first + self.budget - 1) // self.budget)
        if reset:
            self.blocks.clear()
            self.received.clear()
            self.stride = stride
        while self.blocks and self.blocks[0][0][-1] < first:
            self.blocks.popleft()
        if self.blocks:
            indices, x, y = self.blocks[0]
            offset = indices.searchsorted(first)
            if offset:
                self.blocks[0] = indices[offset:], x[offset:], y[offset:]
        self.last = None

    def add(self, start, x, y, visible, received=None):
        if self.stride == 1:
            pos = np.flatnonzero(visible)
        else:
            # 每段取一个带确定性偏移的原始点，避免等间隔抽取锁定在同一扫描相位。
            step = self.stride
            groups = np.arange(start // step, (start + len(x) + step - 1) // step, dtype=np.int64)
            jitter = ((groups * 2654435761) % 4294967296) * step // 4294967296
            pos = groups * step + jitter - start
            pos = pos[(pos >= 0) & (pos < len(x))]
            pos = pos[visible[pos]]
        if pos.size:
            self.blocks.append((pos + start, x[pos], y[pos]))
            if received is not None:
                self.received.append(received)

    def fit(self, source):
        if not self.blocks:
            return None
        if self.last is None:
            _, xs, ys = zip(*self.blocks)
            self.last = fit_points(np.concatenate(xs), np.concatenate(ys), source)
        return self.last


@dataclass(frozen=True)
class PointFit:
    layout: WaveLayout
    top: int
    base: int

    def suggestion(self, profile):
        proposal = {'layout': asdict(self.layout), 'height_anchor': [self.top, self.base]}
        saved = profile.layout
        if (saved and saved.baseline and profile.settings.track_points
                and (saved.width, saved.height) == (self.layout.width, self.layout.height)):
            proposal['tracked_layout'] = asdict(adjusted_layout(self, saved, profile.settings))
        return proposal


def fit_points(x, y, source):
    """两端低电平估计基线，中央高分位估计顶部，主体左右边缘确定中心和框宽。"""
    from .waveform_detection import BaselineROI, WaveLayout

    if len(x) < 128:
        return None
    dx = 592 / (source.scan_max - source.scan_min)
    dy = 432 / (source.beam_max - source.beam_min)
    left, right = np.percentile(x, [.5, 99.5])
    span = right - left
    if span * dx < 64:
        return None
    ends = (y[x <= left + .13 * span], y[x >= right - .13 * span])
    middle = y[np.abs(x - (left + right) / 2) < .22 * span]
    if min(map(len, ends)) < 6 or len(middle) < 16:
        return None
    lows = [np.percentile(edge, 5) for edge in ends]
    floor = min(lows)
    peak = np.percentile(middle, 99.5)
    height = peak - floor
    if height * dy < 40 or abs(lows[0] - lows[1]) * dy > 14:
        return None
    if any(np.mean(abs(side - floor) <= max(12 / dy, height * .05)) < .25 for side in ends):
        return None
    level = (y - floor) / height
    body = (level > .17) & (level < .88)
    sides = x[body]
    if len(sides) < 12:
        return None
    a, b = np.percentile(sides, [1, 99])
    center_v = (a + b) / 2
    if b - a < span * .25:
        return None
    # 两条水平线、单侧残影或仅基线不构成可跟踪轮廓。
    for half in (x < center_v, x >= center_v):
        levels = level[body & half]
        if len(levels) < 5 or np.unique((levels * 10).astype(int)).size < 4:
            return None
    crown = x[level >= .95]
    if len(crown) < 8:
        return None
    # 到此才映射至标定坐标。边缘留出一个源像素，和已有七区观察指标一致。
    center = round(float(24 + (center_v - source.scan_min) * dx))
    top = round(float(456 - (peak - source.beam_min) * dy)) - 1
    base = round(float(456 - (floor - source.beam_min) * dy)) + 1
    pad = max(5, round(.045 * (base - top)))
    bottom = base - max(8, round(.08 * (base - top)))
    inner = round(float((b - a) * dx / 2)) + 8
    outer = min(center, 640-center, max(round(float(span * dx / 2)) + 8,
                                        inner + max(8, round(float(span * dx * .1)))))
    if outer < 24 or top + pad + 9 > bottom:
        return None
    inner = min(inner, outer - 8)
    cap = min(inner, max(8, round(float(np.percentile(abs(crown-center_v), 99) * dx)) + 6))
    start = base + 4
    roi = BaselineROI(center - outer, start, 2 * outer, min(21, 480 - start))
    layout = WaveLayout(640, 480, center, max(0, top - pad), top + pad + 1,
                        bottom, outer, inner, cap, roi)
    return PointFit(layout, top, base)


def widths(layout):
    return layout.outer_half_width, layout.inner_half_width, layout.top_half_width


def adjusted_layout(fit, saved, cfg):
    """以标定时的原始位置为锚点保留手调偏移，所有变化仅用于当前帧。"""
    auto = fit.layout
    if not cfg.height_anchor:
        return auto if saved.baseline else replace(auto, baseline=None)
    top, base = cfg.height_anchor
    shift = auto.center_x - (cfg.center_anchor if cfg.center_anchor is not None else saved.center_x)
    center = saved.center_x + shift
    outer, inner, cap = widths(auto)
    if cfg.width_anchor:
        outer, inner, cap = (a + s - r for a, s, r in zip(widths(auto), widths(saved), cfg.width_anchor))
    outer = min(outer, center, saved.width-center)
    y0 = max(0, saved.top_y + fit.top - top)
    split = saved.split_y + fit.top - top
    bottom = min(saved.height, fit.base - round((base-saved.bottom_y)*(fit.base-fit.top)/(base-top)))
    if outer < 16 or split < y0+8 or bottom < split+8:
        return auto
    roi = saved.baseline
    if roi:
        width = min(saved.width, max(16, roi.width + 2*(outer-saved.outer_half_width)))
        x = roi.x + shift - (width-roi.width)//2
        y = min(saved.height-8, max(0, roi.y + fit.base - base))
        roi = replace(roi, x=max(0, min(saved.width-width, x)), width=width,
                      y=y, height=min(roi.height, saved.height-y))
    return replace(saved, top_y=y0, split_y=split, bottom_y=bottom, center_x=center,
                   outer_half_width=outer, inner_half_width=max(8, min(inner, outer-8)),
                   top_half_width=max(8, min(cap, outer)), baseline=roi)


class PointTracker:
    def __init__(self):
        self.last = None

    def follow(self, fit, saved, cfg):
        if fit is None:
            return None, self.last
        current = adjusted_layout(fit, saved, cfg)
        # 小幅量化抖动不移动框。始终比较上次实际显示值，慢漂仍会跟上。
        if self.last is not None:
            def coords(layout):
                roi = layout.baseline
                return (layout.center_x, layout.top_y, layout.split_y, layout.bottom_y,
                        *widths(layout), *((roi.x, roi.y, roi.width, roi.height) if roi else ()))
            if all(abs(a-b) <= 2 for a, b in zip(coords(current), coords(self.last))):
                current = self.last
        self.last = current
        return (fit.top, fit.base), current
