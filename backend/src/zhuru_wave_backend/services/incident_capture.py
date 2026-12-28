"""在判定线程按状态沿触发。归档线程独立编码，不等待下一次 UI 拉帧。"""
from collections import deque
from dataclasses import dataclass

import numpy as np

from .display_sampling import legacy_stride
from .incident_store import now
from .incident_replay import ReplayBuffer
from .live_wave_capture import VOLTS
from .sample_check.clipped import SIDE_QUALITIES
from .scope_data import snapshot_data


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
        self.replay = ReplayBuffer(store)
        self.actor = None
        self.active = None
        self.in_ng = False
        self.pending = []
        self.recent = deque()
        self.last = 0.
        self.started = 0.
        self.incident_id = None
        self.replay_uid = None
        self.first_uid = None
        self.elapsed = 0.

    def _end(self, reason):
        self.in_ng = False
        if self.active:
            self.elapsed += max(0., self.last-self.started)
            self.store.submit_followup(self.store.finish, self.active, reason, now(), self.elapsed)
            self.active = None

    def reset(self):
        self._end('interrupted')
        for clip in self.pending:
            self._flush(clip)
        self.pending.clear()
        self.recent.clear()
        self.replay.reset()

    def _flush(self, clip):
        last = clip.chunks[-1]
        lo, hi = clip.geometry
        cut = clip.first > lo-round(CONTEXT*clip.rate) or last.start+len(last.samples) < clip.stop
        meta = dict(first=clip.first, rate=clip.rate, geometry=[lo, hi], truncated=cut)
        self.store.submit_followup(self.store.save_wave, clip.uid, meta, clip.matrix)

    def _live(self, cap, raw):
        chunk = cap.previous
        if chunk is None:
            return
        self.recent.append(chunk)
        if cap.reader.hardware:
            # 只保留有界的触发块引用。完成判定时当前块已属于下一窗。
            oldest = chunk.start - MAX_POINTS
            while len(self.recent) > 4097 or self.recent[0].start + len(self.recent[0].samples) <= oldest:
                self.recent.popleft()
            return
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

    def _trigger_wave(self, uid, cap, live, lo, hi):
        # 独立触发只归档判定窗。时间列是采样序号折算值，不能当作跨触发实时时间。
        pipe = cap.pipeline
        if live:
            first = max(lo, self.recent[0].start)
            blocks = self.recent
        else:
            first = max(lo, pipe.base + pipe.lo)
            blocks = pipe.blocks(first - pipe.base, min(hi, first + MAX_POINTS) - pipe.base)
        stop = min(hi, first + MAX_POINTS)
        if first >= stop:
            self.store.submit_followup(self.store.save_wave, uid, {'truncated': True}, None)
            return
        values = np.empty((stop - first, 3), dtype='<f8')
        ttl = np.empty(stop-first, dtype="<f4") if pipe.ttl is not None else None
        gaps = set(getattr(pipe.recording, 'break_offsets', ()))
        cuts = gaps.copy()
        triggers = {}
        stride = 0 if live else legacy_stride(pipe.recording)
        if stride:
            cuts.update(range((first//stride + 1)*stride, stop, stride))
        pos = first
        for block in blocks:
            if block.start >= stop:
                break
            end = min(stop, block.start + len(block.samples))
            if end <= pos:
                continue
            if block.start > pos:
                break
            rows = block.samples[pos - block.start:end - block.start]
            if live:
                cuts.add(block.start)
                triggers[block.start] = (len(block.samples), int(block.host_ms))
            elif block.triggers is not None:
                cuts.update(map(int, block.triggers[:, 0]))
                for start, count, stamp in block.triggers:
                    triggers[int(start)] = (int(count), int(stamp))
            if ttl is not None:
                ttl[pos-first:end-first] = rows[:, pipe.ttl]
            for k, column in enumerate(pipe.columns, 1):
                values[pos - first:end - first, k] = rows[:, column]
            pos = end
        values[:pos-first, 0] = np.arange(first, pos) / pipe.rate
        meta = dict(first=first, rate=pipe.rate, geometry=[lo, hi], truncated=first != lo or pos != hi)
        meta['cuts'] = sorted(i-first for i in cuts if first < i < pos)
        meta['breaks'] = sorted(i-first for i in gaps if first < i < pos)
        index = []
        for start, (count, stamp) in sorted(triggers.items()):
            a, b = max(first, start), min(pos, start+count)
            if a < b:
                index.append((a-first, b-a, stamp))
        self.store.submit_followup(self.store.save_wave, uid, meta, values[:pos-first] if pos > first else None,
                                   ttl[:pos-first] if ttl is not None else None, index)

    def _signal(self, uid, cap, live, raw):
        summary = cap.summary
        lo = int(summary['geometry_start'])
        hi = lo+int(summary['geometry_samples'])
        if raw:
            lo, hi = raw['first_sample'], raw['end_sample']
        if cap.pipeline.recording is not None and (not live or cap.continuity_unverified):
            self._trigger_wave(uid, cap, live, lo, hi)
            return
        rate = float(cap.pipeline.rate)
        pad = round(CONTEXT*rate)
        if live:
            first = max(lo-pad, self.recent[0].start)
            self.pending.append(Pending(uid, first, hi+pad, rate, (lo, hi), list(self.recent)))
            return
        # CSV 保留导入时的时间列。
        base = cap.pipeline.base
        first, stop = max(base, lo-pad), min(base+len(cap.data), hi+pad)
        if stop-first > MAX_POINTS:
            first = max(first, lo)
            stop = min(stop, first+MAX_POINTS)
        values = cap.data[first-base:stop-base].copy()
        meta = dict(first=first, rate=rate, geometry=[lo, hi],
                    truncated=first>lo-pad or stop<hi+pad)
        self.store.submit_followup(self.store.save_wave, uid, meta, values)

    def observe(self, source, cap, detector, result, live, *, freeze=None, incident_id=None):
        self.replay_uid = None
        if not self.store.enabled or not self.store.worker:
            return
        try:
            status = result['status']
            raw = result.get('raw_check')
            if raw and raw['mode'] != 'decide':
                raw = None
            if raw and not self.in_ng and len(raw.get('windows', ())) > 1:
                # 回放一帧可能同时完成短窗和整秒窗，首次建档保留最早确认的样点范围。
                for row in raw['windows']:
                    if row.get('early') and row.get('status') == 'NG':
                        raw = dict(row, mode='decide', windows=raw['windows'])
                        status = 'NG'
                        result = dict(result, raw_check=raw, status=status, reason='RAW_MEASURING')
                        break
            if live:
                if cap.quality not in ('', 'ACQUISITION_FILLING', 'ACQUISITION_CONTINUITY_UNVERIFIED'):
                    self.reset()
                    return
                self._live(cap, raw)
            self.last = result['time_s']
            # 硬件稀疏触发正在积累第二秒，既有报警等待完整窗再决定是否结束。
            if raw and raw.get('phase') == 'filling' and not raw.get('windows') and cap.continuity_unverified:
                return
            # 报警后的首个稳定侧边窗还在确认，等下一窗区分恢复和中断。
            if (self.in_ng and raw and status == 'WARMUP' and raw.get('quality') in SIDE_QUALITIES
                    and raw.get('hit') is False):
                return
            if status != 'NG':
                self._end('recovered' if status == 'OK' else 'interrupted')
                return
            if self.in_ng:
                return
            self.in_ng = True
            self.started = self.last
            # 同一会话的事件编号跨短暂恢复保持不变。只累计 NG 时长，不重写首帧或重复打包。
            if incident_id and incident_id == self.incident_id and self.first_uid:
                if self.store.resume(self.first_uid):
                    self.active = self.first_uid
                return
            self.incident_id = incident_id
            self.first_uid = None
            self.elapsed = 0.
            projection = None
            display = None
            if result.get('signal'):
                projection = {k:getattr(cap.source, k) for k in (
                    'scan_min','scan_max','beam_min','beam_max','raw_window_s')}
                pipe = cap.pipeline
                if pipe.recording is not None and (not live or cap.continuity_unverified):
                    projection.update(scan_channel=cap.source.scan_channel, beam_channel=cap.source.beam_channel,
                                      ttlb_channel=cap.source.ttlb_channel)
                    metadata = pipe.recording.metadata
                    if not live and metadata.get('continuity') == 'UNVERIFIED_vendor_normal_trigger_windows_may_have_gaps':
                        projection['continuity'] = metadata['continuity']
                    projection['origin'] = 'hantek_sdk_direct_normal' if live else metadata.get('source', 'incident')
                    projection['volts_per_div'] = ([VOLTS[n] for n in cap.source.device_ranges] if live
                                                   else metadata.get('hardware_volts_per_div'))
                elif source in ('demo','live_demo'):
                    projection['origin'] = 'live_demo'
                # 只在首次确认 NG 时固定主画面，原始归档仍独立截取判定窗。
                try:
                    display = freeze() if freeze else snapshot_data(cap)
                    display['protect_crossings'] = True
                except Exception:
                    self.store.failure()
            self.active = self.store.begin(source, detector, result, self.actor, projection, display)
            self.first_uid = self.active
            # 重提醒也会冻结新画面，但只有首次建档才能创建回放锚点。
            self.replay_uid = self.active
            if self.active and result.get('signal'):
                try:
                    self._signal(self.active, cap, live, raw)
                except Exception:
                    self.store.failure()
                    self.store.submit_followup(self.store.save_wave, self.active, {'truncated':True}, None)
        except Exception:
            self.store.failure()
            self.reset()
