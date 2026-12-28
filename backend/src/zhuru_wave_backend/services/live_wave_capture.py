"""实时波形只向后取窗，NORMAL 独立触发不互相拼接。"""
from collections import deque
import time

import numpy as np
from loguru import logger

from .acquisition import Acquisition, CHANNELS
from .dual_trace import classify, contours
from .recording_session import SampleBlock
from .waveform_pipeline import AnalysisWindow, WaveformPipeline

VOLTS = (.002, .005, .01, .02, .05, .1, .2, .5, 1., 2., 5., 10.)


class LiveWindow:
    """向公共投影和信号统计提供只读 SampleBlock，最多保留一个形态窗口。"""
    metadata = {}

    def __init__(self, source, mask):
        self.channels = tuple(ch for i, ch in enumerate(CHANNELS) if mask & (1 << i))
        self.columns = (0, 1)
        self.ttlb_column = None
        if source.kind == 'hantek':
            self.columns = tuple(self.channels.index(ch) for ch in (source.scan_channel, source.beam_channel))
            if source.ttlb_channel:
                self.ttlb_column = self.channels.index(source.ttlb_channel)
        self.samples = None

    def append(self, chunk, length, trigger):
        samples = chunk.samples
        if not trigger and self.samples is not None and length > len(samples):
            samples = np.concatenate((self.samples[-(length-len(samples)):], samples))
        self.samples = samples
        self.samples.flags.writeable = False
        self.rate = chunk.rate
        self.start_index = chunk.start + len(chunk.samples) - len(samples)
        self.triggers = (np.array([[chunk.start, len(samples), chunk.host_ms]], dtype='uint64')
                         if trigger else None)
        return AnalysisWindow(len(samples)-len(chunk.samples), len(samples),
                              max(0, len(samples)-length), len(samples))

    def blocks(self, first, stop):
        yield SampleBlock(self.start_index+first, self.samples[first:stop], self.channels, self.triggers)


class LiveWaveCapture:
    width, height = 640, 480

    def __init__(self, source, *, start=True):
        self.source = source
        self.reader = Acquisition(source)
        self.window = LiveWindow(source, self.reader.mask)
        self.continuity_unverified = self.reader.hardware
        self.trace_enabled = True
        self.empty_mask = np.zeros((self.height, self.width), bool)
        self.trace_failed = False
        self.fps = max(30., 1/source.raw_window_s)
        self.previous = self.pipeline = self.summary = None
        # 仅留只读引用，标定按钮按需构图，采集线程不拼接波形。
        self.calibration_chunks = deque(maxlen=128)
        self.gaps = 0
        self.started = time.monotonic()
        self.last_stats = self.reader.stats()
        self.health = {}
        self.quality = ''
        self.trace_cache = None
        self._overlay_interval = 0.
        self._overlay = None
        if start:
            self.reader.start()


    def release(self):
        self.reader.close()

    def read(self):
        self.accept(*self.reader.take())

    def preview(self):
        # 仅归档异常证据时创建静态图。
        frame = np.zeros((self.height, self.width, 3), np.uint8)
        if self.summary:
            frame[:, :, 1] = self.pipeline.trace * 255
        return frame

    def _diagnose(self, pipeline, now):
        if not self.trace_enabled:
            return {'trace_state': 'disabled'}
        try:
            if not self.reader.hardware and self.trace_cache and now-self.trace_cache['trace_end_s'] < .5:
                return self.trace_cache
            block = next(self.window.blocks(0, len(self.window.samples)))
            x, y, valid = pipeline.gated(block)
            result = classify(contours(x, y, valid, block.start, block.triggers))
            self.trace_cache = dict(result, trace_begin_s=max(0., now-len(x)/pipeline.rate), trace_end_s=now)
            return self.trace_cache
        except Exception:
            if not self.trace_failed:
                logger.warning('Live multi-trace diagnostic failed')
                self.trace_failed = True
            return {'trace_state': 'error'}

    def reset_overlay(self, raw_detection):
        # 旧七区主判定依赖逐块栅格，只有硬件原始主判定可复用观察量。
        self._overlay = None
        self._overlay_interval = (min(1000 / 30, self.source.raw_window_s * 500)
                                  if raw_detection and self.reader.hardware else 0.)

    def _reuse_overlay(self, chunk, now, queued):
        if self._overlay is None:
            return False
        stamp, rendered, _ = self._overlay
        interval = self._overlay_interval
        if chunk.host_ms <= stamp:
            return False
        if chunk.host_ms - stamp < interval:
            return True
        # 只在当前块落后一个显示周期且还有更新块时合并过期观察帧。
        # 严重积压时先把原始触发追上来，只降频已过时的辅助观察量。
        lag = now - chunk.received
        refresh = .25 if lag >= .25 else .1
        return queued > 0 and lag > 1/30 and now - rendered < refresh

    def accept(self, chunk, stats):
        prev = self.previous
        gap = (stats['restarts'] != self.last_stats['restarts'] or
               stats['dropped'] != self.last_stats['dropped'] or
               (prev is not None and (chunk is None or chunk.sequence != prev.sequence+1
                                      or chunk.start != prev.start+len(prev.samples)
                                      or chunk.rate != prev.rate or chunk.received-prev.received > .5)))
        self.last_stats = stats
        self.gaps += int(gap)
        self.health = dict(stats, gaps=self.gaps, sequence=None, sample_rate=None, host_ms=None,
                           sample_start=None, received_ms=None, queue_ms=None)
        self.previous = chunk
        self.summary = None
        self.quality = ''
        if gap or chunk is None:
            self.window.samples = self.trace_cache = None
            self._overlay = None
            self.calibration_chunks.clear()
        if chunk is None:
            self.quality = 'ACQUISITION_OFFLINE' if stats['offline'] else 'ACQUISITION_WAITING'
            return
        if self.reader.hardware:
            cutoff = chunk.received - self.source.capture_window_ms / 1000
            while self.calibration_chunks and self.calibration_chunks[0].received <= cutoff:
                self.calibration_chunks.popleft()
            self.calibration_chunks.append(chunk)
        now = time.monotonic()
        self.health.update(sequence=chunk.sequence, sample_rate=chunk.rate, host_ms=chunk.host_ms,
                           sample_start=chunk.start, received_ms=round((chunk.received-self.started)*1000, 2),
                           queue_ms=round((now-chunk.received)*1000, 2))
        length = (len(chunk.samples) if self.reader.hardware else
                  round(self.source.raw_window_s * chunk.rate))
        window = self.window.append(chunk, length, self.reader.hardware)
        if self.pipeline is None or self.pipeline.rate != chunk.rate:
            projection = self.pipeline.projection if self.pipeline else None
            self.pipeline = WaveformPipeline(self.source, length/chunk.rate, recording=self.window,
                                             hi=length, unverified=self.reader.hardware)
            self.pipeline.set_projection(projection)
            if self.reader.hardware:
                self.pipeline.limits = [8*VOLTS[self.source.device_ranges[CHANNELS.index(ch)]]/255
                                        for ch in self.window.channels]
        pipeline = self.pipeline
        # 本地索引每次从 0 开始，不能把相同索引当成同一批数据。
        pipeline.previous = None
        pipeline.base = self.window.start_index
        if self._reuse_overlay(chunk, now, stats['queued']):
            # 只复用七区栅格和辅助诊断。每块仍累计跟踪点和峰值，独立统计、
            # 显示、归档并送入原始检测，不能把前一帧的样点或门控重复送检。
            _, _, overlay = self._overlay
            pipeline.points.trigger(chunk.start, chunk.received, self.source.raw_window_s, chunk.rate)
            pipeline.points.add(chunk.start, *pipeline.gated(chunk), chunk.received)
            self.summary = pipeline.summarize(window, peak_hits=overlay['peak_hits'])
            self.summary.update(overlay, geometry_updated=False)
        else:
            # 空包已消费重连计数，恢复首块仍需隔离断线前的定位缓存。
            pipeline.project(window, received=chunk.received if self.reader.hardware else None,
                             gap=gap or prev is None)
            self.summary = pipeline.summarize(window)
            overlay = self._diagnose(pipeline, chunk.received-self.started)
            self.summary.update(overlay, geometry_updated=True)
            if self._overlay_interval and not gap:
                geometry = {k: self.summary[k] for k in ('peak_hits', 'geometry_start', 'geometry_samples')}
                self._overlay = chunk.host_ms, now, {**overlay, **geometry}
        if gap:
            self.quality = 'ACQUISITION_GAP'
        elif self.reader.hardware:
            self.quality = 'ACQUISITION_CONTINUITY_UNVERIFIED'
        elif len(self.window.samples) < length:
            self.quality = 'ACQUISITION_FILLING'
