"""只消费新增样点。连续流按采样时间，独立触发按主机完成时刻归窗。"""

import itertools
from dataclasses import dataclass, field

import numpy as np
from loguru import logger

from .cycle import Decisions
from .metrics import evaluate, no_merge

# 限制单窗内存及极端索引的计算量，超出预算不截短后判正常。
MAX_POINTS = 5_000_000
MAX_TRIGGERS = 4096


@dataclass
class Bucket:
    start: int
    first: int
    axes: list = field(default_factory=list)
    times: list = field(default_factory=list)
    error: str = ''

    def add(self, axes, stop, host=None):
        if self.error:
            return
        if stop - self.first > MAX_POINTS or len(self.times) >= MAX_TRIGGERS:
            self.error = 'capacity'
            self.axes.clear()
            return
        self.axes.append(axes)
        if host is not None:
            self.times.append(host)

    def check(self, cfg, steps, stop):
        if self.error:
            return {'quality': self.error, 'hit': None}
        if self.times:
            edges = [1000 * self.start, *self.times, 1000 * stop]
            if len(self.times) < 8 or max(b - a for a, b in itertools.pairwise(edges)) > 250:
                return {'quality': 'trigger_gap', 'hit': None}
            blocks = self.axes
        else:
            blocks = [tuple(np.concatenate(parts) for parts in zip(*self.axes))]
        return evaluate(blocks, steps, cfg)


class SampleStream:
    def __init__(self, cfg):
        self.cfg = cfg
        self.reported = False
        self.reset()

    def reset(self):
        self.decision = Decisions(self.cfg)
        self.current = self.pending = self.latest = None
        self.origin = self.host_origin = self.expected = self.rate = None
        self.partial = []
        self.partial_id = None
        self.finished = []

    def _publish(self, bucket, stop, end, metrics):
        row = dict(metrics, start=bucket.start, stop=stop, first_sample=bucket.first, end_sample=end)
        self.latest = self.decision.push(row)
        self.finished.append(self.latest)

    def _close(self, stop, end):
        b = self.current
        metrics = b.check(self.cfg, self.steps, stop)
        # 先单独验证后一秒，换片、削波或门控中断不得被扩窗掩盖。
        if self.pending:
            prev, prior = self.pending
            self.pending = None
            if metrics['quality'] in ('ok', 'few_contours') and end - prev.first <= MAX_POINTS:
                prev.axes.extend(b.axes)
                prev.times.extend(b.times)
                self._publish(prev, stop, end, prev.check(self.cfg, self.steps, stop))
                return
            self._publish(prev, b.start, b.first, prior)
        if no_merge(metrics):
            self._publish(b, stop, end, metrics)
        else:
            self.pending = (b, metrics)
            self.latest = None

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
            self.current = Bucket(0, first)
        elapsed = stamp - self.host_origin
        second = elapsed // 1000
        if second < self.current.start or (self.current.times and elapsed < self.current.times[-1]):
            raise ValueError('触发时钟倒退')
        if second != self.current.start:
            previous = self.current.start
            self._close(previous + 1, first)
            if second > previous + 1:
                # 跨越整秒的断点只产生一条无效记录，不补造样点或循环填充。
                self.current = Bucket(previous + 1, first, error='trigger_gap')
                self._close(second, first)
            self.current = Bucket(second, first)
        if not pieces:
            self.current.error = 'capacity'
            return
        if not self.current.error:
            # 小触发持有整个大块视图会延长跨块缓存寿命，统一只保留有效区间。
            axes = tuple(np.concatenate(p) for p in zip(*pieces))
            self.current.add(axes, end, elapsed)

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

    def feed(self, pipe, summary, live=False):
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
            self._indexed(pipe, first, end)
        elif pipe.unverified:
            self.reset()
            return {'status': 'UNKNOWN', 'phase': 'invalid', 'quality': 'missing_index'}
        else:
            self._continuous(pipe, first, end)
        if not live and end == pipe.base + pipe.hi and self.pending:
            prev, metrics = self.pending
            self._publish(prev, prev.start + 1, self.current.first, metrics)
            self.pending = None
        return self.latest or {'status': 'WARMUP', 'phase': 'filling', 'quality': 'pending'}

    def apply(self, data, pipe, summary, live):
        if self.cfg.mode == 'off':
            return
        try:
            raw = self.feed(pipe, summary, live)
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
