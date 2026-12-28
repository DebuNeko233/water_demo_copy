"""只消费新增样点。连续流按采样时间，独立触发按主机完成时刻归窗。"""

import itertools
from dataclasses import dataclass, field

import numpy as np
from loguru import logger

from . import legacy
from .cycle import Decisions
from .early import EarlyWindow, MAX_POINTS, MAX_TRIGGERS, MIN_TRIGGERS, MAX_TRIGGER_GAP_MS
from .metrics import evaluate, no_merge
from .sections import TriggerSections


def _merge_group(metrics):
    # 只允许同一工况扩窗。低幅度待确认时不拿下一片的波形补齐。
    quality = metrics['quality']
    if quality in ('top_clipped', 'flat'):
        return quality
    if quality == 'ok' or not no_merge(metrics):
        return 'active'
    return None


@dataclass
class Bucket:
    start: int
    first: int
    axes: list = field(default_factory=list)
    times: list = field(default_factory=list)
    error: str = ''
    sections: TriggerSections | None = None

    @property
    def few_triggers(self):
        return 0 < len(self.times) < MIN_TRIGGERS

    def add(self, axes, stop, host=None, prepared=None):
        if self.error:
            return
        if stop - self.first > MAX_POINTS or len(self.times) >= MAX_TRIGGERS:
            self.error = 'capacity'
            self.axes.clear()
            self.sections = None
            return
        self.axes.append(axes)
        if host is not None:
            self.times.append(host)
            if self.sections is not None:
                if prepared is None:
                    self.sections.add(axes)
                else:
                    self.sections.merge(prepared)

    def check(self, cfg, steps, stop):
        if self.error:
            return {'quality': self.error, 'hit': None}
        if self.times:
            edges = [1000 * self.start, *self.times, 1000 * stop]
            if max(b - a for a, b in itertools.pairwise(edges)) > MAX_TRIGGER_GAP_MS:
                return {'quality': 'trigger_gap', 'hit': None}
            blocks = self.axes
        else:
            blocks = [tuple(np.concatenate(parts) for parts in zip(*self.axes))]
        return evaluate(blocks, steps, cfg, self.sections.points if self.sections else None)


class SampleStream:
    def __init__(self, cfg):
        self.cfg = cfg
        self.reported = False
        self.reset()

    def reset(self):
        self.decision = Decisions(self.cfg)
        self.queue_ms = 0
        self.early = EarlyWindow(self.cfg)
        self.current = self.pending = self.latest = None
        self.origin = self.host_origin = self.expected = self.rate = None
        self.partial = []
        self.partial_id = None
        self.finished = []

    def _publish(self, bucket, stop, end, metrics):
        # 稀疏首秒仅用于选取可合并的工况，未凑够触发数不能用于确认或换片计时。
        if bucket.few_triggers and metrics['quality'] != 'capacity':
            metrics = {'quality': 'trigger_gap', 'hit': None}
        if metrics['quality'] == 'trigger_gap':
            self.decision = Decisions(self.cfg)
        if metrics['quality'] != 'ok':
            self.early.reset()
        row = dict(metrics, start=bucket.start, stop=stop, first_sample=bucket.first, end_sample=end)
        self.latest = self.decision.push(row)
        self.finished.append(self.latest)

    def _close(self, stop, end):
        b = self.current
        metrics = b.check(self.cfg, self.steps, stop)
        group = _merge_group(metrics)
        if self.pending:
            prev, prior = self.pending
            self.pending = None
            if (
                group and group == _merge_group(prior)
                and end - prev.first <= MAX_POINTS
                and len(prev.times) + len(b.times) <= MAX_TRIGGERS
            ):
                if prev.sections and b.sections:
                    prev.sections.merge(b.sections)
                else:
                    prev.sections = None
                prev.axes.extend(b.axes)
                prev.times.extend(b.times)
                self._publish(prev, stop, end, prev.check(self.cfg, self.steps, stop))
                return
            self._publish(prev, b.start, b.first, prior)
        if group and (b.few_triggers or metrics.get('sparse') or metrics['quality'] == 'few_contours'):
            self.pending = (b, metrics)
            self.latest = None
        else:
            self._publish(b, stop, end, metrics)

    def _continuous(self, pipe, first, end):
        if self.current is None:
            self.current = Bucket(0, first)
        offset = first - pipe.base
        while first < end:
            second = self.current.start + 1
            if pipe.data is None:
                boundary = self.origin + round(second * self.rate)
            else:
                times = pipe.data[:, 0]
                boundary = pipe.base + int(
                    times.searchsorted(times[self.origin - pipe.base] + second - 1e-10)
                )
                if (
                    boundary == len(times) + pipe.base
                    and times[-1] + 1 / self.rate - times[self.origin - pipe.base] < second - 1e-7
                ):
                    boundary += 1
            limit = min(end, boundary)
            if limit <= first:
                raise ValueError('无效采样时钟')
            for block in pipe.blocks(offset, limit - pipe.base):
                self.current.add(pipe.gated(block), block.start + len(block.samples))
            if limit == boundary:
                self._close(second, limit)
                self.current = Bucket(second, limit)
            first, offset = limit, limit - pipe.base

    def _trigger(self, first, end, stamp, pieces):
        if self.host_origin is None:
            self.host_origin = stamp
            self.current = Bucket(0, first, sections=TriggerSections(self.cfg))
        elapsed = stamp - self.host_origin
        second = elapsed // 1000
        if second < self.current.start or (self.current.times and elapsed < self.current.times[-1]):
            raise ValueError('触发时钟倒退')
        if second != self.current.start:
            previous = self.current.start
            # 跨秒空档可能被两个合法的窗边距掩盖，例如 800 ms 到 1200 ms。
            if (
                second == previous + 1 and self.current.times and not self.current.error
                and elapsed - self.current.times[-1] > MAX_TRIGGER_GAP_MS
            ):
                self.current.error = 'trigger_gap'
            self._close(previous + 1, first)
            if second > previous + 1:
                # 跨越整秒的断点只产生一条无效记录，不补造样点或循环填充。
                self.current = Bucket(previous + 1, first, error='trigger_gap')
                self._close(second, first)
            self.current = Bucket(second, first, sections=TriggerSections(self.cfg))
        if not pieces:
            self.early.reset()
            self.current.error = 'capacity'
            return
        if not self.current.error:
            # 小触发持有整个大块视图会延长跨块缓存寿命，统一只保留有效区间。
            axes = tuple(np.concatenate(p) for p in zip(*pieces))
            # 同一次触发只取一次截面。常规整秒和快速滑窗都按原始触发边界使用。
            sections = TriggerSections(self.cfg)
            sections.add(axes)
            self.current.add(axes, end, elapsed, prepared=sections)
            if self.current.error or self.pending or self.cfg.mode != 'decide':
                self.early.reset()
                return
            early = self.early.advance(elapsed, first, axes, sections, self.steps, self.decision, self.queue_ms)
            if early:
                self.decision.confirm_early(early['stop'])
                self.latest = early
                self.finished.append(early)

    def _indexed(self, pipe, first, end):
        for block in pipe.blocks(first - pipe.base, end - pipe.base):
            axes = pipe.gated(block)
            block_end = block.start + len(block.samples)
            for row in block.triggers:
                start, length, stamp = map(int, row)
                if start < self.origin:
                    continue  # 选段或跳转落在触发中间。
                if start != self.partial_id:
                    self.partial_id, self.partial = start, []
                if length <= MAX_POINTS:
                    a = max(0, start - block.start)
                    b = min(block_end, start + length) - block.start
                    self.partial.append(tuple(v[a:b] for v in axes))
                if start + length <= block_end:
                    self._trigger(start, start + length, stamp, self.partial)
                    self.partial_id, self.partial = None, []

    def feed(self, pipe, summary, live=False, *, queue_ms=0):
        self.finished = []
        first = summary['start_index']
        end = first + summary['samples']
        if self.expected is not None and (self.expected != first or self.rate != pipe.rate):
            self.reset()
        self.expected, self.rate = end, pipe.rate
        if not summary['samples']:
            self.reset()
            return {'status': 'UNKNOWN', 'phase': 'invalid', 'quality': 'few_points'}
        if self.origin is None:
            self.origin = first
            self.steps = tuple(pipe.limits[i] for i in pipe.columns) if pipe.limits else None
        if summary['triggers'] is not None:
            self.queue_ms = queue_ms if live else 0
            self._indexed(pipe, first, end)
        elif pipe.unverified:
            if live or not legacy.supported(pipe):
                self.reset()
                return legacy.MISSING.copy()
            for row in legacy.completed(pipe, self.origin, first, end, self.cfg, self.latest):
                self.latest = row
                self.finished.append(row)
            if not self.latest and end == pipe.base + pipe.hi:
                return legacy.MISSING.copy()
        else:
            self._continuous(pipe, first, end)
        if not live and end == pipe.base + pipe.hi and self.pending:
            prev, metrics = self.pending
            self._publish(prev, prev.start + 1, self.current.first, metrics)
            self.pending = None
        return self.latest or {'status': 'WARMUP', 'phase': 'filling', 'quality': 'pending'}

    def apply(self, data, pipe, summary, live, *, queue_ms=0):
        if self.cfg.mode == 'off':
            return
        try:
            raw = self.feed(pipe, summary, live, queue_ms=queue_ms)
        except Exception:  # noqa: BLE001 - 隔离可选判据，失败后不发布 OK。
            if not self.reported:
                logger.warning('Raw waveform analysis failed')
                self.reported = True
            self.reset()
            raw = {'status': 'UNKNOWN', 'phase': 'invalid', 'quality': 'algorithm_error'}
        data['raw_check'] = dict(raw, mode=self.cfg.mode, windows=self.finished)
        if self.cfg.mode != 'decide':
            return
        # 七区继续显示和记分。原始流只推进一次确认，不能再被帧级时间门槛滤掉。
        data['algorithms'] = {k: dict(v, mode='observe') for k, v in data['algorithms'].items()}
        ng = raw['status'] == 'NG'
        data['algorithms']['raw_check'] = {
            'mode': 'decide',
            'reason': '',
            'invalid': [],
            'hits': [],
            'scores': [],
            'triggered': ng,
        }
        data.update(
            status=raw['status'],
            reason='RAW_' + raw['phase'].upper(),
            triggered_algorithms=['raw_check'] if ng else [],
            abnormal_run_s=raw.get('abnormal_run_s', 0.0),
            invalid_regions=[],
            bad_regions=[],
            bad_pairs=[],
            baseline_bad=False,
        )
