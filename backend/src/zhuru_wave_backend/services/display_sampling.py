"""显示抽稀与触发边界。始终返回原始样点的下标，不合成电压。"""
from types import SimpleNamespace

import numpy as np


def legacy_stride(recording):
    """旧录制没有触发索引。仅在清单和块内 ADC 码、块间跳变都吻合时设置画笔断点。"""
    from .sample_check import legacy

    if not legacy.supported(SimpleNamespace(recording=recording)):
        return 0
    width = legacy.BLOCK
    offset = -recording.start_index % width
    count = min(32, (recording.frames - offset) // width)
    if count < 8 or len(recording.channels) < 2:
        return 0
    values = np.concatenate([b.samples for b in recording.blocks(offset, offset + count * width)])
    x, y = values[:, :2].T
    return width if legacy.matches_grid(x.reshape(count, width), y.reshape(count, width)) else 0


def edge_samples(valid, budget, x, y, bounds):
    """在点数预算内，把平缓段的冗余点分配给陡边。跳过的隐藏点永远不参与。"""
    rank = np.linspace(0, len(valid)-1, budget, dtype=np.intp)
    idx = valid[rank]
    if budget < 12:
        return idx
    left, right, bottom, top = bounds
    dx = np.abs(np.diff(x[idx])) / (right - left)
    dy = np.abs(np.diff(y[idx])) / (top - bottom)
    edges = np.flatnonzero((dy > .24) & (dx < .12) & (np.diff(rank) > 1))
    if not len(edges):
        return idx
    # 按可见点顺序插回原始采样。优先补每段中点，然后向两边细分。
    width = rank[edges+1] - rank[edges]
    offsets = np.rint(width[:, None] * np.array([.5, .25, .75, .125, .375, .625, .875])).astype(np.intp)
    inside = (offsets > 0) & (offsets < width[:, None])
    extra = (rank[edges, None] + offsets).T[inside.T]
    _, first = np.unique(extra, return_index=True)
    extra = extra[np.sort(first)]
    # 不删除相邻点、端点、急转点或现有大跳变两端。
    cost = dx + dy
    candidates = np.arange(1, budget-1, 2)
    scores = cost[candidates-1] + cost[candidates]
    flat = candidates[scores < .06]
    n = min(len(flat), len(extra), budget // 4)
    if not n:
        return idx
    remove = flat[np.argpartition(scores[scores < .06], n-1)[:n]]
    rank[remove] = extra[:n]
    return valid[np.sort(rank)]
