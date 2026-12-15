"""仅供显示的电压序列。过滤和限流在分析之后，不写回原始采样。"""
from base64 import b64encode
from collections import deque

import numpy as np

MAX_POINTS = 48_000


def encode(x, y, visible, cuts, *, dots=False, budget=MAX_POINTS):
    """小端 float32 XY 交错，尾部每点一字节，1 表示可与前一点连线。"""
    indices = np.flatnonzero(visible)
    if not len(indices):
        return ''
    # 先标明断笔再降采样。任何被略过的消隐、触发边界仍会阻止连线。
    breaks = np.r_[True, np.diff(indices) != 1]
    if len(cuts):
        edges = np.searchsorted(indices, cuts)
        breaks[edges[edges < len(indices)]] = True
    if len(indices) > budget:
        chosen = np.linspace(0, len(indices)-1, budget, dtype=np.intp)
        group = np.cumsum(breaks)[chosen]
        breaks = np.r_[True, np.diff(group) != 0]
        indices = indices[chosen]
    xy = np.column_stack((x[indices], y[indices])).astype('<f4', copy=False)
    links = np.zeros(len(indices), 'u1') if dots else (~breaks).astype('u1')
    return b64encode(xy.tobytes() + links.tobytes()).decode('ascii')


def packet(source, batches, *, reset, begin, end):
    return dict(format='xy-f32le-link-v1', batches=batches, reset=reset,
                begin=begin, end=end, bounds=[source.scan_min, source.scan_max,
                                             source.beam_min, source.beam_max])


def section(pipe, lo, hi, budget):
    out = []
    for block in pipe.blocks(lo, hi):
        x, y, valid = pipe.gated(block)
        cuts = [] if block.triggers is None else block.triggers[:, 0].astype('i8') - block.start
        out.append(encode(x, y, pipe._visible(x, y, valid), cuts,
                          dots=pipe.unverified and block.triggers is None,
                          budget=max(1, round(budget*len(x)/(hi-lo)))))
    return out


def snapshot_data(cap):
    pipe = cap.pipeline
    lo, hi = pipe.previous.geometry
    return packet(cap.source, [dict(start=lo, stop=hi, paths=section(pipe, lo, hi, MAX_POINTS))],
                  reset=True, begin=lo, end=hi)


class DisplayWindow:
    """离线按样点更新，实时按收到时间保留。慢客户端仅丢显示增量。"""

    def __init__(self):
        self.last = None
        self.pending = deque(maxlen=64)
        self.reset = True

    def offline(self, cap):
        pipe = cap.pipeline
        lo, hi = pipe.previous.geometry
        reset = self.last is None or not lo <= self.last <= hi
        start = lo if reset else self.last
        batches = []
        # 首次/跳转时拆成短段，后续可按时间移除过期的余辉。
        step = max(1, round(pipe.rate/30))
        for a in range(start, hi, step):
            b = min(a+step, hi)
            limit = max(1, round(MAX_POINTS*(b-a)/(hi-start)))
            # 帧边界本身不是断笔。多取前一个样点，由同一门控和触发逻辑决定能否连接。
            paths = section(pipe, max(lo, a-1), b, min(limit, 12000))
            batches.append(dict(start=a, stop=b, paths=paths))
        self.last = hi
        return packet(cap.source, batches, reset=reset, begin=lo, end=hi)

    def ingest(self, cap):
        chunk = cap.previous
        if chunk is None or cap.quality == 'ACQUISITION_GAP':
            self.pending.clear()
            self.reset = True
        if chunk is None:
            return
        pipe = cap.pipeline
        x, y = (chunk.samples[:, col] for col in pipe.columns)
        valid = (chunk.samples[:, pipe.ttl] < .2 if pipe.ttl is not None
                 else np.ones(len(x), dtype=bool))
        # 每个硬件块独立编码。首点始终断开，绝不把相邻触发拼成一条线。
        path = encode(x, y, pipe._visible(x, y, valid), [], budget=4096)
        self.pending.append(dict(start=chunk.received, stop=chunk.received, paths=[path]))

    def live(self, cap, now):
        lo = now - cap.source.raw_window_s
        items = [b for b in self.pending if b['stop'] >= lo]
        self.pending.clear()
        result = packet(cap.source, items, reset=self.reset, begin=lo, end=now)
        self.reset = False
        return result
