"""同步采样、互不重叠的信号统计区间和独立的七区形态窗口。"""
from dataclasses import dataclass
import math

import cv2
import numpy as np

from .collector_recording import BLOCK_FRAMES
from .recording_session import SampleBlock
from .dual_trace import diagnose
from .point_tracking import PointWindow
from .waveform_projection import accumulate


@dataclass(frozen=True)
class AnalysisWindow:
    first: int
    stop: int
    geometry_first: int
    geometry_stop: int

    @property
    def geometry(self):
        return self.geometry_first, self.geometry_stop


class WaveformPipeline:
    width, height = 640, 480

    def __init__(self, source, duration, *, recording=None, data=None, lo=0, base=0,
                 unverified=False, hi=None):
        self.source, self.duration = source, duration
        self.recording, self.data = recording, data
        self.lo = lo
        self.hi = hi if recording else len(data)
        self.base = recording.start_index if recording else base
        self.rate = recording.rate if recording else 1 / float(np.median(np.diff(data[:, 0])))
        self.columns = recording.columns if recording else (0, 1)
        self.ttl = recording.ttlb_column if recording else None
        self.unverified = unverified
        # 时间步长只由分析窗决定。渲染可以批量取结果，不参与区间划分。
        self.fps = max(30., 1 / source.raw_window_s)
        self.count = max(1, math.ceil(duration * self.fps - 1e-9))
        self.density = np.zeros((self.height, self.width), np.int64)
        self.previous = None
        self.points = PointWindow()
        self.projection = None
        self.trace = None
        self.limits = self._limits()
        self.trace_interval = None
        self.trace_report = None

    def _limits(self):
        if not self.recording:
            return None
        meta = self.recording.metadata
        volts = meta.get('hardware_volts_per_div')
        if (meta.get('source') != 'hantek_sdk_direct_normal' or not isinstance(volts, list)
                or len(volts) != 4 or not all(type(v) in (int, float) and 0 < v <= 10 for v in volts)):
            return None
        # 采集端的标称换算 (ADC - 128) * 8 * V/div / 255，仅提示触及量程。
        return [8 * volts[i] / 255 for i in range(4) if self.recording.parts[0][1].mask & (1 << i)]

    def _position(self, seconds):
        if seconds >= self.duration:
            return self.hi
        if self.recording:
            return min(self.hi, self.lo + math.ceil(seconds * self.rate - 1e-7))
        return int(self.data[:, 0].searchsorted(seconds))

    def sample_span(self, t, width):
        """离线前向窗口。到达选区末尾后保持最后一个完整窗口。"""
        start = min(t, max(0., self.duration-width))
        right = self.hi if t >= self.duration-width else self._position(start+width)
        return self._position(start), right

    def window(self, i):
        t = i / self.fps
        end = self.duration if i+1 == self.count else (i+1) / self.fps
        return AnalysisWindow(self._position(t), self._position(end),
                              *self.sample_span(t, self.source.raw_window_s))

    def blocks(self, first, stop):
        if self.recording:
            yield from self.recording.blocks(first, stop)
        else:
            for offset in range(first, stop, BLOCK_FRAMES):
                yield SampleBlock(self.base+offset, self.data[offset:min(stop, offset+BLOCK_FRAMES), 1:],
                                  (self.source.scan_channel, self.source.beam_channel), None)

    def gated(self, block):
        values = block.samples
        x, y = (values[:, col] for col in self.columns)
        valid = (values[:, self.ttl] < .2 if self.ttl is not None else
                 np.ones(len(x), dtype=bool))
        return x, y, valid

    def _visible(self, x, y, valid):
        s = self.source
        return (valid & (x >= s.scan_min) & (x <= s.scan_max)
                & (y >= s.beam_min) & (y <= s.beam_max))

    def _accumulate(self, first, stop, sign, received=None, *, collect=True):
        s = self.source
        bounds = self.projection or (s.scan_min, s.scan_max, s.beam_min, s.beam_max)
        x0, x1, y0, y1 = bounds
        for block in self.blocks(first, stop):
            x, y, valid = self.gated(block)
            if sign > 0 and collect:
                self.points.add(block.start, x, y, valid, received)
            inside = valid & (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
            accumulate(block.samples, self.columns, inside, bounds, sign, self.density)

    def set_projection(self, bounds):
        """重投影当前观察栅格，计数和判定仍使用原始电压。"""
        if bounds != self.projection:
            self.projection = bounds
            if self.previous:
                self.density.fill(0)
                self._accumulate(*self.previous.geometry, 1, collect=False)
                self._refresh_trace()

    def project(self, window, *, received=None, gap=False):
        old = self.previous
        lo, hi = window.geometry
        if old and old.geometry == window.geometry:
            return False
        rolling = old and old.geometry_first <= lo < old.geometry_stop <= hi
        if received is not None:
            if gap:
                self.points = PointWindow()
            self.points.trigger(self.base+lo, received, self.source.raw_window_s, self.rate)
        else:
            self.points.begin(self.base+lo, self.base+hi, reset=not rolling)
        if rolling:
            self._accumulate(old.geometry_first, lo, -1)
            self._accumulate(old.geometry_stop, hi, 1)
        else:
            self.density.fill(0)
            self._accumulate(lo, hi, 1, received)
        self.previous = window
        self._refresh_trace()
        return True

    def _refresh_trace(self):
        # 七区沿用历史一像素邻域，计数栅格不膨胀。
        self.trace = cv2.dilate((self.density > 0).astype(np.uint8),
                                np.ones((3, 3), np.uint8)).astype(bool)

    def dual_trace(self, index):
        tick = math.floor(2*index/self.fps + 1e-10)
        if tick != self.trace_interval:
            self.trace_report = diagnose(self, tick)
            self.trace_interval = tick
        return self.trace_report

    def summarize(self, window, *, peak_hits=None):
        valid_count = outside = rails = 0
        sums = [0., 0.]
        periods = []
        last_high = last_cross = last_trigger = None
        trigger_count = 0
        host_start = host_end = None
        for block in self.blocks(window.first, window.stop):
            x, y, valid = self.gated(block)
            n = int(valid.sum())
            valid_count += n
            outside += n - int(self._visible(x, y, valid).sum())
            sums[0] += x.sum(where=valid, dtype=float)
            sums[1] += y.sum(where=valid, dtype=float)
            if self.limits:
                hit = np.zeros(len(x), dtype=bool)
                for col in self.columns:
                    step = self.limits[col]
                    v = block.samples[:, col]
                    hit |= (v <= -127.5*step) | (v >= 126.5*step)
                rails += int(hit.sum())
            rows = block.triggers
            if rows is not None:
                trigger_count += len(rows) - int(last_trigger == int(rows[0, 0]))
                if host_start is None:
                    host_start = int(rows[0, 2])
                host_end = int(rows[-1, 2])
            elif self.unverified:
                continue
            # SCAN 用未消隐的整路电压。仅在同一触发窗内计算有滞回的上穿间距。
            edges = [0]
            if block.triggers is not None:
                edges.extend(int(r)-block.start for r in rows[1:, 0])
            edges.append(len(x))
            for j, (a, b) in enumerate(zip(edges, edges[1:])):
                trigger = int(rows[j, 0]) if block.triggers is not None else 0
                if trigger != last_trigger:
                    last_high = last_cross = None
                    last_trigger = trigger
                signal = x[a:b]
                # 固定以 0 V 为中心，单极性或无完整周期时不输出估计。
                band = .05 * float(np.ptp(signal))
                if not band:
                    continue
                pos = np.flatnonzero(np.abs(signal) >= band)
                if not len(pos):
                    continue
                high = signal[pos] > 0
                rising = high & ~np.r_[True if last_high is None else last_high, high[:-1]]
                last_high = bool(high[-1])
                crosses = pos[rising] + block.start + a
                if len(crosses):
                    if last_cross is not None:
                        periods.append(int(crosses[0])-last_cross)
                    periods.extend(np.diff(crosses).tolist())
                    last_cross = int(crosses[-1])
        return dict(start_index=self.base+window.first, samples=window.stop-window.first,
                    valid=valid_count, outside=outside, rail_samples=rails if self.limits else None,
                    mean_scan=sums[0]/valid_count if valid_count else None,
                    mean_beam=sums[1]/valid_count if valid_count else None,
                    triggers=trigger_count or None, host_first_ms=host_start, host_last_ms=host_end,
                    periods=len(periods), period_s=float(np.median(periods)/self.rate) if periods else None,
                    geometry_start=self.base+window.geometry_first,
                    geometry_samples=window.geometry_stop-window.geometry_first,
                    peak_hits=int(self.density.max()) if peak_hits is None else peak_hits)
