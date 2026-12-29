"""用门控后的电压对定位主体和基线。内部保留原七区几何供观察指标复用。"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, replace
from math import expm1
from typing import TYPE_CHECKING

import numpy as np

from .crown_band import MAX_CROWN_HALF, crown_band, shoulder_bounds

if TYPE_CHECKING:
    from .waveform_detection import WaveLayout


def baseline_span(x, y, base, height, adc=0.):
    """门控后低电平的左右端点。两端缺失时不借用主体或仪表量程的中点。"""
    if height <= 0 or not len(x):
        return None
    low = x[np.abs(y - base) <= max(height * .055, adc * 2)]
    if len(low) < 24:
        return None
    # 两端各取一段分位带，降低稀疏数据和离散 ADC 码引起的中心跳动。
    edge = np.percentile(low, [.3, .5, .7, 99.3, 99.5, 99.7])
    left, right = edge[:3].mean(), edge[3:].mean()
    span = right - left
    if not np.isfinite(span) or span <= 0:
        return None
    # 两端各需多点支持，防止单个回扫点成为端点。
    if min(np.count_nonzero(low <= left + span * .08),
           np.count_nonzero(low >= right - span * .08)) < 4:
        return None
    return float(left), float(right)


def center_offset(centers, bounds):
    """宽轮廓中心相对基线中点的偏移量，归一到基线全宽的百分比。"""
    if bounds is None or len(centers) < 2:
        return None
    left, right = bounds
    return float((np.median(centers) - (left + right) / 2) * 100 / (right - left))


class PointWindow:
    """复用投影时已经读取的原始块，不为跟踪反复读取整段录制。"""
    budget = 24576

    def __init__(self):
        self.blocks = deque()
        self.stride = 1
        self.last = None
        self.received = deque()
        self.peaks = deque()
        self.bounds = None

    def trigger(self, first, received, duration, rate):
        # 触发之间不连点。只合并短时间内的电压分布，单次触发可能只扫过一侧。
        self.stride = max(1, int(np.ceil(rate * duration / self.budget)))
        while self.blocks and (self.received[0] < received-duration
                               or len(self.blocks) >= 128
                               or first-self.blocks[0][0][0] >= self.budget * self.stride):
            self.received.popleft()
            self.blocks.popleft()
            self.peaks.popleft()
        self.last = None

    def begin(self, first, stop, *, reset):
        stride = max(1, (stop - first + self.budget - 1) // self.budget)
        if reset:
            self.blocks.clear()
            self.peaks.clear()
            self.received.clear()
            self.stride = stride
        while self.blocks and self.blocks[0][0][-1] < first:
            self.blocks.popleft()
            self.peaks.popleft()
        if self.blocks:
            indices, x, y = self.blocks[0]
            offset = indices.searchsorted(first)
            if offset:
                self.blocks[0] = indices[offset:], x[offset:], y[offset:]
            pos, peaks = self.peaks[0]
            cut = pos.searchsorted(first)
            self.peaks[0] = pos[cut:], peaks[cut:]
        self.last = None

    def add(self, start, x, y, valid, received=None):
        step = self.stride
        if received is not None and step > 1 and len(valid):
            # 独立触发只给门控有效点分配抽样预算，避免窄脉冲窗口再次变稀。
            step = max(1, int(np.ceil(step * np.count_nonzero(valid) / len(valid))))
        if step == 1:
            pos = np.flatnonzero(valid)
        else:
            # 每段取一个带确定性偏移的原始点，避免等间隔抽取锁定在同一扫描相位。
            groups = np.arange(start // step, (start + len(x) + step - 1) // step, dtype=np.int64)
            jitter = ((groups * 2654435761) % 4294967296) * step // 4294967296
            pos = groups * step + jitter - start
            pos = pos[(pos >= 0) & (pos < len(x))]
            pos = pos[valid[pos]]
        if pos.size:
            self.blocks.append((pos + start, x[pos], y[pos]))
            # 抽稀前单独保留各小段中至少连续三个有效点支持的峰值。
            # 顶部和两肩均可入选，孤立高码和门控外回扫不能抬高框。
            if step > 1 and len(y) >= 3:
                z = np.where(valid, y, -np.inf)
                floor3 = np.minimum(np.minimum(z[:-2], z[1:-1]), z[2:])
                groups = np.arange(0, len(floor3), 128)
                self.peaks.append((groups + start, np.maximum.reduceat(floor3, groups)))
            else:
                self.peaks.append((np.empty(0, dtype=int), np.empty(0)))
            if received is not None:
                self.received.append(received)

    def fit(self, source, projection=None):
        if not self.blocks:
            return None
        if self.last is None or self.bounds != projection:
            _, xs, ys = zip(*self.blocks)
            peak = max((v.max() for _, v in self.peaks if v.size), default=-np.inf)
            self.bounds = projection
            self.last = fit_points(np.concatenate(xs), np.concatenate(ys), source, peak, projection)
        return self.last


@dataclass(frozen=True)
class PointFit:
    layout: WaveLayout
    top: int
    base: int
    peak_y: int
    projection: tuple[float, float, float, float] | None = None

    def suggestion(self, profile):
        proposal = {'layout': asdict(self.layout), 'height_anchor': [self.top, self.base]}
        saved = profile.layout
        if (saved and saved.baseline and profile.settings.track_points
                and (saved.width, saved.height) == (self.layout.width, self.layout.height)):
            proposal['tracked_layout'] = asdict(adjusted_layout(self, saved, profile.settings))
        return proposal


def fit_points(x, y, source, supported=-np.inf, projection=None):
    """基线两端决定中心，顶部平台的水平中线决定 5、6 区位置。"""
    from .waveform_detection import BaselineROI, WaveLayout

    if len(x) < 128 or not np.isfinite(x).all() or not np.isfinite(y).all():
        return None
    floor, plateau = np.percentile(y, [5, 95])
    height = plateau - floor
    baseline = baseline_span(x, y, floor, height)
    if baseline is None:
        return None
    left, right = baseline
    span, center_v = right - left, (left + right) / 2
    # 上沿取全宽有效峰值，宽度和双侧证据仍参考平台，以免局部尖角拉高截面。
    high = np.sort(np.partition(y, -3)[-3:])
    peak = max(supported, high[-1] if high[-1]-high[0] <= .04*height else high[0])
    level = (y - floor) / height
    body = (level > .17) & (level < .88)
    sides = x[body]
    if len(sides) < 12:
        return None
    a, b = np.percentile(sides, [1, 99])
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
    # 旧标定可能裁掉峰或基线。只有越界才扩展内部投影，不修改量程或显示设置。
    nominal = (source.scan_min, source.scan_max, source.beam_min, source.beam_max)
    x0, x1, y0, y1 = projection or nominal
    l, r = min(left, a), max(right, b)
    if l < x0:
        x0 = float(l - .1 * span)
    if r > x1:
        x1 = float(r + .1 * span)
    if floor < y0:
        y0 = float(floor - .1 * height)
    if peak > y1:
        y1 = float(peak + .1 * height)
    dx, dy = 592 / (x1 - x0), 432 / (y1 - y0)
    if span * dx < 64 or height * dy < 40:
        return None
    ends = (y[x <= left + .06 * span], y[x >= right - .06 * span])
    if min(map(len, ends)) < 6:
        return None
    if abs(np.percentile(ends[0], 5) - np.percentile(ends[1], 5)) * dy > 14:
        return None
    # 稀疏窗要求低电平占两端各两成。密集窗可由足量实点支撑，避免换片
    # 过渡时两组基线同时存在就丢失定位，仍排除孤立的低电平噪点。
    for side in ends:
        n = np.count_nonzero(abs(side - floor) <= max(12 / dy, height * .055))
        if n < max(4, min(.20 * len(side), 32), .12 * len(side)):
            return None
    center = round(float(24 + (center_v - x0) * dx))
    peak_y = round(float(456 - (peak - y0) * dy)) - 1
    band = crown_band(x, y, left, right, floor, plateau, peak)
    # 稀疏窗无法可靠分列时先用全窗高分位估计平台，不能让孤立尖峰决定中线。
    if band is None:
        middle = plateau
        half = min(MAX_CROWN_HALF * height, max(.045 * height, peak - plateau + .012 * height))
    else:
        middle, half = band
    shoulders = shoulder_bounds(x, y, left, right, floor, middle)
    if shoulders:
        half = min(MAX_CROWN_HALF * (middle - floor), max(half, middle - shoulders[2]))
    top = round(float(456 - (middle - y0) * dy))
    # 选择基线带的下沿，保持旧接口的 base + 4 安全间隔。
    low = y[np.abs(y-floor) <= .055*height]
    lower, upper = np.percentile(low, [.1, 98])
    base = round(float(456 - (lower - y0) * dy)) + 1
    pad = max(5, int(np.ceil(half * dy)))
    bottom = min(base - 5, round(float(456 - (upper - y0) * dy)) - 3)
    inner = round(float(max(center_v-a, b-center_v) * dx)) + 8
    outer = min(center, 640-center, max(round(float(span * dx / 2)) + 12,
                                        inner + max(8, round(float(span * dx * .1)))))
    pad = min(pad, top, bottom - top - 8)
    if outer < 24 or pad < 4:
        return None
    inner = min(inner, outer - 8)
    cap = min(inner, max(8, round(float(np.percentile(abs(crown-center_v), 99) * dx)) + 6))
    if shoulders:
        radius = max(center_v - shoulders[0], shoulders[1] - center_v)
        cap = min(outer, max(cap, int(np.ceil(radius * dx))))
    start = base + 4
    if start > 472:
        return None
    roi = BaselineROI(center - outer, start, 2 * outer, min(21, 480 - start))
    layout = WaveLayout(640, 480, center, top - pad, top + pad,
                        bottom, outer, inner, cap, roi)
    bounds = (x0, x1, y0, y1)
    return PointFit(layout, top, base, peak_y, None if bounds == nominal else bounds)


def preserve_guard(fit, saved, anchor, previous):
    """观察范围扩大时，旧框仍锚定原来的基线电压和水平中心，只有顶边追峰。"""
    x0, x1, y0, y1 = previous
    l, r, b, t = fit.projection
    sx, sy = (x1 - x0) / (r - l), (y1 - y0) / (t - b)

    def px(x):
        return round(24 + (x - 24) * sx + 592 * (x0 - l) / (r - l))

    def py(y):
        return round(456 + (y - 456) * sy - 432 * (y0 - b) / (t - b))

    roi = saved.baseline
    if roi:
        roi = replace(roi, x=px(roi.x), y=py(roi.y),
                      width=max(16, round(roi.width*sx)), height=max(8, round(roi.height*sy)))
    outer = round(saved.outer_half_width*sx)
    bottom = py(saved.bottom_y)
    split = min(fit.layout.split_y, bottom-8)
    if outer < 16 or split < 8 or fit.top >= bottom-8:
        return None
    try:
        layout = replace(saved, center_x=px(saved.center_x), top_y=min(fit.layout.top_y, split-8),
                         split_y=split, bottom_y=bottom, outer_half_width=outer,
                         inner_half_width=max(8, min(outer-8, round(saved.inner_half_width*sx))),
                         top_half_width=max(8, round(saved.top_half_width*sx)), baseline=roi)
    except ValueError:
        # 极端越界导致旧框投影不足最小尺寸，保留上一帧，不重学基线。
        return None
    return replace(fit, layout=layout, base=py(anchor[1]) if anchor else bottom)


def adjusted_layout(fit, saved, cfg):
    """有锚点时保留顶框的手调偏移，否则让顶框中线贴合实测顶端。"""
    ref_top = cfg.height_anchor[0] if cfg.height_anchor else (saved.top_y + saved.split_y) // 2
    current = saved.follow_top(fit.top - ref_top)
    if not cfg.height_anchor:
        return current
    # 只扩展顶框，不重新学习基线中心和侧边的参考宽度。
    width = min(saved.outer_half_width, max(saved.top_half_width, fit.layout.top_half_width))
    current = replace(current, top_half_width=width)
    # 保留手动偏移和原有高度。倾斜或尖角超出原范围时，上下同步扩展。
    extra = (fit.layout.split_y - fit.layout.top_y - (current.split_y - current.top_y)) // 2
    extra = min(extra, current.top_y, current.bottom_y - current.split_y - 8)
    if extra <= 0:
        return current
    return replace(current, top_y=current.top_y - extra, split_y=current.split_y + extra)


class PointTracker:
    def __init__(self):
        self.last = None
        self.updated = None

    def follow(self, fit, saved, cfg, at=None):
        # 连续流按采样时间释放；单次快照和跳转直接使用当前峰值。
        dt = at - self.updated if at is not None and self.updated is not None else None
        self.updated = at
        if fit is None:
            return None, self.last
        current = adjusted_layout(fit, saved, cfg)
        if self.last is not None:
            # 只平滑中线位移。半高变化不应被当成整个顶部移动。
            delta = round((current.top_y + current.split_y - self.last.top_y - self.last.split_y) / 2)
            if abs(delta) <= 2:
                current = current.follow_top(-delta)
            elif delta > 0 and dt is not None and 0 < dt <= .5:
                current = current.follow_top(max(1, round(-delta * expm1(-dt / .18))) - delta)
        self.last = current
        return (fit.top, fit.base), current
