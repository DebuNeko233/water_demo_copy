"""仅供显示的电压序列。过滤和限流在分析之后，不写回原始采样。"""
from base64 import b64encode
from collections import deque

import numpy as np

MAX_POINTS = 48_000


def encode(x, y, visible, cuts=(), *, join=False, budget=MAX_POINTS):
    """按采样顺序传输可见电压。首个标记指示是否连接上一个显示块的末点。"""
    indices = np.flatnonzero(visible)
    if not len(indices):
        return ''
    if len(indices) > budget:
        indices = indices[np.linspace(0, len(indices)-1, budget, dtype=np.intp)]
    xy = np.column_stack((x[indices], y[indices])).astype('<f4', copy=False)
    links = np.ones(len(indices), 'u1')
    links[0] = join
    # 消隐只过滤样点。真实缺口即使落在被过滤或抽稀的区间中也要断开。
    if len(cuts):
        edges = np.searchsorted(indices, cuts)
        links[edges[edges < len(indices)]] = 0
    return b64encode(xy.tobytes() + links.tobytes()).decode('ascii')


def packet(source, batches, *, reset, begin, end):
    return dict(format='xy-f32le-link-v1', batches=batches, reset=reset,
                begin=begin, end=end, bounds=[source.scan_min, source.scan_max,
                                             source.beam_min, source.beam_max])


def snapshot_data(cap):
    points = cap.pipeline.points
    if points.received:
        # 硬件单个触发可能只有半条边，静态标定画面与定位共用同一组门控样点。
        batches = []
        for indices, x, y in points.blocks:
            path = encode(x, y, np.ones(len(x), bool), join=bool(batches))
            batches.append(dict(start=int(indices[0]), stop=int(indices[-1])+1, paths=[path]))
        return packet(cap.source, batches, reset=True, begin=batches[0]['start'], end=batches[-1]['stop'])
    return DisplayWindow().offline(cap)


class DisplayWindow:
    """离线按样点更新，实时按收到时间保留。慢客户端仅丢显示增量。"""

    def __init__(self):
        self.last = None
        self.pending = deque(maxlen=64)
        self.reset = True
        self.join = False
        self.gaps = np.empty(0, dtype=np.int64)

    def _section(self, pipe, lo, hi, budget):
        paths = []
        for block in pipe.blocks(lo, hi):
            x, y, valid = pipe.gated(block)
            visible = pipe._visible(x, y, valid)
            # 正常触发和文件分段不改变样点顺序，只有录制明确标记的缺口才断笔。
            cuts = ()
            if self.gaps.size:
                a, b = self.gaps.searchsorted([block.start, block.start+len(x)])
                cuts = self.gaps[a:b] - block.start
            path = encode(x, y, visible, cuts, join=self.join,
                          budget=max(1, round(budget*len(x)/(hi-lo))))
            if path:
                paths.append(path)
                self.join = True
            if len(cuts) and not visible[cuts[-1]:].any():
                self.join = False
        return paths

    def offline(self, cap):
        pipe = cap.pipeline
        lo, hi = pipe.previous.geometry
        reset = self.last is None or not lo <= self.last <= hi
        if reset:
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
            paths = self._section(pipe, a, b, min(limit, 12000))
            batches.append(dict(start=a, stop=b, paths=paths))
        self.last = hi
        return packet(cap.source, batches, reset=reset, begin=lo, end=hi)

    def ingest(self, cap):
        chunk = cap.previous
        if (chunk is None or cap.quality == 'ACQUISITION_GAP'
                or len(self.pending) == self.pending.maxlen):
            self.pending.clear()
            self.join = False
            self.reset = True
        if chunk is None:
            return
        pipe = cap.pipeline
        x, y = (chunk.samples[:, col] for col in pipe.columns)
        valid = (chunk.samples[:, pipe.ttl] < .2 if pipe.ttl is not None
                 else np.ones(len(x), dtype=bool))
        path = encode(x, y, pipe._visible(x, y, valid), join=self.join, budget=4096)
        if not path:
            return
        self.join = True
        self.pending.append(dict(start=chunk.received, stop=chunk.received, paths=[path]))

    def live(self, cap, now):
        lo = now - cap.source.raw_window_s
        items = [b for b in self.pending if b['stop'] >= lo]
        self.pending.clear()
        result = packet(cap.source, items, reset=self.reset, begin=lo, end=now)
        self.reset = False
        return result
