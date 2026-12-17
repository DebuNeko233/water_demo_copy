"""仅供显示的电压序列。过滤和限流在分析之后，不写回原始采样。"""
from base64 import b64encode
from collections import deque

import numpy as np

MAX_POINTS = 48_000


def encode(x, y, visible, cuts=(), *, join=False, budget=MAX_POINTS):
    """按采样顺序传输可见电压。首个标记指示是否连接上一个显示块的末点。"""
    return _path(x, y, _select(np.flatnonzero(visible), budget), cuts, join)


def _select(indices, budget):
    if len(indices) > budget:
        return indices[np.linspace(0, len(indices)-1, budget, dtype=np.intp)]
    return indices


def _path(x, y, indices, cuts, join):
    if not len(indices):
        return ''
    xy = np.column_stack((x[indices], y[indices])).astype('<f4', copy=False)
    links = np.ones(len(indices), 'u1')
    links[0] = join
    # 消隐只过滤样点。真实缺口即使落在被过滤或抽稀的区间中也要断开。
    if len(cuts):
        edges = np.searchsorted(indices, cuts)
        links[edges[edges < len(indices)]] = 0
    return b64encode(xy.tobytes() + links.tobytes()).decode('ascii')


def timed_path(x, y, visible, rate, *, start=0, previous=None, triggers=None,
               cuts=(), join=False, budget=MAX_POINTS, positions=None):
    """附加绘图时间步长，保留原路径，关闭拟合时仍按原连线规则显示。"""
    valid = np.flatnonzero(visible)
    idx = _select(valid, budget)
    path = _path(x, y, idx, cuts, join)
    if not path:
        return '', '', previous
    # 12 微秒只检测实际缺口，不能因抽稀或采样间隔本身较长而切断慢速波形。
    limit = max(1, rate * 12e-6)
    pos = idx + start if positions is None else positions[idx]
    delta = np.diff(pos, prepend=previous if previous is not None else pos[0])
    if not join or delta[0] > limit:
        delta[0] = 0
    if positions is not None or idx is valid:
        delta[delta > limit] = 0
    else:
        breaks = valid[1:][np.diff(valid) > limit]
        delta[np.searchsorted(idx, breaks[breaks <= idx[-1]])] = 0
    if triggers is not None and len(triggers):
        # 每次独立触发重新拟合。块从触发中段开始时，不重复切断前一批的尾部。
        starts = triggers[:, 0].astype(np.int64)
        starts = starts[(starts > (previous if previous is not None else -1)) & (starts <= pos[-1])]
        delta[np.searchsorted(pos, starts)] = 0
    delta[(delta < 0) | (delta > 65535)] = 0
    return path, b64encode(delta.astype('<u2').tobytes()).decode('ascii'), int(pos[-1])


def packet(source, batches, *, reset, begin, end, rate):
    return dict(format='xy-f32le-link-v1', batches=batches, reset=reset, sample_rate=rate,
                begin=begin, end=end, bounds=[source.scan_min, source.scan_max,
                                             source.beam_min, source.beam_max])


def snapshot_data(cap):
    points = cap.pipeline.points
    if points.received:
        # 硬件单个触发可能只有半条边，静态标定画面与定位共用同一组门控样点。
        batches = []
        for indices, x, y in points.blocks:
            path, steps, _ = timed_path(x, y, np.ones(len(x), bool), cap.pipeline.rate,
                                        positions=indices, join=bool(batches))
            batches.append(dict(start=int(indices[0]), stop=int(indices[-1])+1, paths=[path], steps=[steps]))
        return packet(cap.source, batches, reset=True, rate=cap.pipeline.rate, begin=batches[0]['start'], end=batches[-1]['stop'])
    return DisplayWindow().offline(cap)


class DisplayWindow:
    """离线按样点更新，实时按收到时间保留。慢客户端仅丢显示增量。"""

    def __init__(self):
        self.last = None
        self.last_point = None
        self.pending = deque(maxlen=64)
        self.reset = True
        self.join = False
        self.gaps = np.empty(0, dtype=np.int64)

    def _section(self, pipe, lo, hi, budget):
        paths, steps = [], []
        for block in pipe.blocks(lo, hi):
            x, y, valid = pipe.gated(block)
            visible = pipe._visible(x, y, valid)
            # 正常触发和文件分段不改变样点顺序，只有录制明确标记的缺口才断笔。
            cuts = ()
            if self.gaps.size:
                a, b = self.gaps.searchsorted([block.start, block.start+len(x)])
                cuts = self.gaps[a:b] - block.start
            path, timing, self.last_point = timed_path(
                x, y, visible, pipe.rate, start=block.start, previous=self.last_point,
                triggers=block.triggers, cuts=cuts, join=self.join,
                budget=max(1, round(budget*len(x)/(hi-lo))))
            if path:
                paths.append(path)
                steps.append(timing)
                self.join = True
            if len(cuts) and not visible[cuts[-1]:].any():
                self.join = False
        return paths, steps

    def offline(self, cap):
        pipe = cap.pipeline
        lo, hi = pipe.previous.geometry
        reset = self.last is None or not lo <= self.last <= hi
        if reset:
            self.last_point = None
            self.join = False
            gaps = getattr(pipe.recording, 'break_offsets', ())
            self.gaps = np.asarray(gaps, dtype=np.int64)
        start = lo if reset else self.last
        batches = []
        # 首次/跳转时拆成短段，后续可按时间移除过期的余辉。
        step = max(1, round(pipe.rate/30))
        for a in range(start, hi, step):
            b = min(a+step, hi)
            limit = max(1, round(MAX_POINTS*(b-a)/(hi-start)))
            paths, steps = self._section(pipe, a, b, min(limit, 12000))
            batches.append(dict(start=a, stop=b, paths=paths, steps=steps))
        self.last = hi
        return packet(cap.source, batches, reset=reset, begin=lo, end=hi, rate=pipe.rate)

    def ingest(self, cap):
        chunk = cap.previous
        if (chunk is None or cap.quality == 'ACQUISITION_GAP'
                or len(self.pending) == self.pending.maxlen):
            self.pending.clear()
            self.last_point = None
            self.join = False
            self.reset = True
        if chunk is None:
            return
        pipe = cap.pipeline
        x, y = (chunk.samples[:, col] for col in pipe.columns)
        valid = (chunk.samples[:, pipe.ttl] < .2 if pipe.ttl is not None
                 else np.ones(len(x), dtype=bool))
        hardware = cap.source.kind == 'hantek'
        path, steps, self.last_point = timed_path(
            x, y, pipe._visible(x, y, valid), pipe.rate,
            start=chunk.start, previous=None if hardware else self.last_point,
            join=self.join, budget=4096)
        if not path:
            return
        self.join = True
        self.pending.append(dict(start=chunk.received, stop=chunk.received, paths=[path], steps=[steps]))

    def live(self, cap, now):
        lo = now - cap.source.raw_window_s
        items = [b for b in self.pending if b['stop'] >= lo]
        self.pending.clear()
        result = packet(cap.source, items, reset=self.reset, begin=lo, end=now,
                        rate=getattr(cap.pipeline, 'rate', 0))
        self.reset = False
        return result
