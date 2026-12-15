"""在判定线程按状态沿触发。归档线程独立编码，不等待下一次 UI 拉帧。"""
from collections import deque
from dataclasses import dataclass

import numpy as np

from .incident_store import now


CONTEXT = .25
MAX_POINTS = 1_000_000


@dataclass
class Pending:
    uid: str
    first: int
    stop: int
    rate: float
    geometry: tuple[int, int]
    chunks: list

    def matrix(self):
        parts = [c.samples[max(0, self.first-c.start):self.stop-c.start] for c in self.chunks]
        values = np.concatenate(parts)
        return np.column_stack(((self.first+np.arange(len(values)))/self.rate, values))


class IncidentCapture:
    def __init__(self, store):
        self.store = store
        self.actor = None
        self.active = None
        self.in_ng = False
        self.pending = []
        self.recent = deque()
        self.last = 0.
        self.started = 0.

    def _end(self, reason):
        self.in_ng = False
        if self.active:
            self.store.submit_followup(self.store.finish, self.active, reason, now(),
                              max(0., self.last-self.started))
            self.active = None

    def reset(self):
        self._end('interrupted')
        for clip in self.pending:
            self._flush(clip)
        self.pending.clear()
        self.recent.clear()

    def _flush(self, clip):
        last = clip.chunks[-1]
        lo, hi = clip.geometry
        cut = clip.first > lo-round(CONTEXT*clip.rate) or last.start+len(last.samples) < clip.stop
        meta = dict(first=clip.first, rate=clip.rate, geometry=[lo, hi], truncated=cut)
        self.store.submit_followup(self.store.save_wave, clip.uid, meta, clip.matrix)

    def _live(self, cap, raw):
        # 仅连续模拟可作主判定。独立触发保持 UNKNOWN，不缓存大吞吐硬件流。
        chunk = cap.previous
        if cap.reader.hardware or chunk is None:
            return
        self.recent.append(chunk)
        # 原始检测最多合并两个一秒窗，可能远长于显示窗口。
        keep = 2. if raw else cap.source.raw_window_s
        oldest = chunk.start+len(chunk.samples)-round((keep+CONTEXT)*chunk.rate)
        while self.recent[0].start+len(self.recent[0].samples) <= oldest:
            self.recent.popleft()
        for clip in self.pending[:]:
            clip.chunks.append(chunk)
            if chunk.start+len(chunk.samples) >= clip.stop:
                self._flush(clip)
                self.pending.remove(clip)

    def _signal(self, uid, cap, live, raw):
        summary = cap.summary
        lo = int(summary['geometry_start'])
        hi = lo+int(summary['geometry_samples'])
        if raw:
            lo, hi = raw['first_sample'], raw['end_sample']
        rate = float(cap.pipeline.rate)
        pad = round(CONTEXT*rate)
        if live:
            first = max(lo-pad, self.recent[0].start)
            self.pending.append(Pending(uid, first, hi+pad, rate, (lo, hi), list(self.recent)))
            return
        # 普通 CSV 保留原始时间列。独立触发的导入录制不会进入 NG。
        base = cap.pipeline.base
        first, stop = max(base, lo-pad), min(base+len(cap.data), hi+pad)
        if stop-first > MAX_POINTS:
            first = max(first, lo)
            stop = min(stop, first+MAX_POINTS)
        values = cap.data[first-base:stop-base].copy()
        meta = dict(first=first, rate=rate, geometry=[lo, hi],
                    truncated=first>lo-pad or stop<hi+pad)
        self.store.submit_followup(self.store.save_wave, uid, meta, values)

    def observe(self, source, cap, detector, result, frame, live):
        if not self.store.enabled or not self.store.worker:
            return
        try:
            status = result['status']
            raw = result.get('raw_check')
            if raw and raw['mode'] != 'decide':
                raw = None
            if live:
                if cap.quality and cap.quality != 'ACQUISITION_FILLING':
                    self.reset()
                self._live(cap, raw)
            self.last = result['time_s']
            if status != 'NG':
                self._end('recovered' if status == 'OK' else 'interrupted')
                return
            if self.in_ng:
                return
            self.in_ng = True
            # 批处理的中间帧可能只投影了掩码，必须在推进到下一帧前还原。
            image = cap.preview() if frame is None else frame.copy()
            self.started = self.last
            projection = None
            if result.get('signal'):
                projection = {k:getattr(cap.source, k) for k in (
                    'scan_min','scan_max','beam_min','beam_max','raw_window_s')}
            self.active = self.store.begin(source, detector, result, image, self.actor, projection)
            if self.active and result.get('signal'):
                try:
                    self._signal(self.active, cap, live, raw)
                except Exception:
                    self.store.failure()
                    self.store.submit_followup(self.store.save_wave, self.active, {'truncated':True}, None)
        except Exception:
            self.store.failure()
            self.reset()
