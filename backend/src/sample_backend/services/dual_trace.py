"""横向双轨迹辅助诊断。保留轮廓出现顺序，不改变七区报警和时间连续性。"""
import numpy as np


def contours(x, y, valid, start, triggers):
    """返回同方向完整轮廓的中心和宽度。只允许同一触发内的小间隙。"""
    if valid.sum() < 32:
        return []
    base, top = np.percentile(y[valid], [5, 95])
    height = top - base
    if height <= 1e-7:
        return []
    # 上下滞回带消除门限附近来回翻转。仅在可见采样间估计半高位置。
    low, high = base+.4*height, base+.6*height
    pos = np.flatnonzero(valid & ((y <= low) | (y >= high)))
    state = y[pos] >= high
    changes = np.flatnonzero(state[1:] != state[:-1])
    if len(changes) < 2:
        return []
    if state[0]:
        changes = changes[1:]
    changes = changes[:len(changes)//2*2]
    a, b = pos[changes], pos[changes+1]
    if not len(a):
        return []
    left, right = a[::2], b[1::2]
    # 至少八个高电平区采样，两个边缘不能跨越回扫或截断波峰。
    ok = (changes[1::2]-changes[::2] >= 8)
    if triggers is not None:
        ends = triggers[:, 0]+triggers[:, 1]
        ok &= ends.searchsorted(left.astype('uint64')+start, 'right') == ends.searchsorted(
            right.astype('uint64')+start, 'right')
    span = x[right]-x[left]
    ok &= span > .20*float(np.ptp(x[valid]))
    mid = pos[(changes[::2]+changes[1::2]+1)//2]
    ok &= (x[mid] > x[left]+.15*span) & (x[mid] < x[right]-.15*span)
    # 有效高电平之间出现长消隐时拒绝该轮廓，避免将左右半幅拼接。
    distance = np.diff(pos)
    max_gap = np.maximum.reduceat(distance, changes)[::2]
    ok &= max_gap <= .22*(right-left)
    # 在两次穿越之间拒绝明显回扫，避免把数个不完整的波峰误连。
    backstep = np.maximum.reduceat(x[pos[:-1]]-x[pos[1:]], changes)[::2]
    ok &= backstep <= .15*span
    cross = x[a] + (x[b]-x[a])*((base+top)/2-y[a])/(y[b]-y[a])
    widths = cross[1::2]-cross[::2]
    ok &= widths > 0
    return list(zip(((cross[::2]+cross[1::2])*.5)[ok], widths[ok]))


def classify(pairs):
    """两组中心需同时满足分离、紧凑、宽度重叠和重复切换条件。"""
    report = dict(trace_state='insufficient', trace_count=0, trace_gap=None,
                  trace_fraction=None, trace_switches=None)
    if not len(pairs):
        return report
    center, width = np.asarray(pairs, dtype=float).T
    typical = np.percentile(width, 85)
    use = (width >= .80*typical) & (width <= 1.2*typical)
    center, width = center[use], width[use]
    n = len(center)
    report['trace_count'] = n
    if n < 16:
        return report
    report['trace_state'] = 'no_evidence'
    # 先估计两个中心，再逐项检查。均匀或单峰分布即使能分组也不应提示。
    minimum = int(np.ceil(.20*n))
    left, right = np.percentile(center, [15, 85])
    for _ in range(8):
        upper = center > (left+right)/2
        if not upper.any() or upper.all():
            return report
        updated = np.median(center[~upper]), np.median(center[upper])
        if updated == (left, right):
            break
        left, right = updated
    gap = float(right-left)
    if gap < .025*typical or gap > .35*typical:
        return report
    upper = center > (left+right)/2
    fraction = float(min(upper.sum(), (~upper).sum()) / n)
    if min(upper.sum(), (~upper).sum()) < minimum:
        return report
    delta = np.abs(center-np.where(upper, right, left))
    if max(np.percentile(delta[side], 80) for side in (upper, ~upper)) > .30*gap:
        return report
    if np.mean(np.abs(center-(left+right)/2) < .15*gap) > .12:
        return report
    if abs(np.median(width[upper])-np.median(width[~upper])) > .12*typical:
        return report
    labels = upper[delta <= .30*gap]
    switches = int(np.count_nonzero(labels[1:] != labels[:-1]))
    if switches >= 4:
        report.update(trace_state='candidate', trace_gap=gap, trace_fraction=fraction,
                      trace_switches=switches)
    return report


def batches(pipeline, first, stop):
    """按触发边界分批，即使一次扫描恰好被文件切开也能一起处理。"""
    from .collector_recording import BLOCK_FRAMES
    rec = pipeline.recording
    if rec is None:
        for block in pipeline.blocks(first, stop):
            yield block.start, None, *pipeline.gated(block)
        return
    starts = rec.index[:, 0]
    while first < stop:
        end = min(first+BLOCK_FRAMES, stop)
        if end < stop:
            i = starts.searchsorted(np.uint64(rec.start_index+end), 'right')-1
            boundary = int(starts[i])-rec.start_index
            if boundary > first:
                end = boundary
        parts = [pipeline.gated(block) for block in pipeline.blocks(first, end)]
        axes = parts[0] if len(parts) == 1 else tuple(np.concatenate(v) for v in zip(*parts))
        start = first+rec.start_index
        yield start, rec.triggers(start, end+rec.start_index), *axes
        first = end


def diagnose(pipeline, tick):
    """离线以名义采样时间每 0.5 秒独立统计，同一片段内的跳转可复现。"""
    begin = tick * .5
    end = min(begin+.5, pipeline.duration)
    first, stop = pipeline._position(begin), pipeline._position(end)
    pairs = []
    indexed = pipeline.recording is not None and pipeline.recording.index is not None
    if indexed or not pipeline.unverified:
        for start, triggers, x, y, valid in batches(pipeline, first, stop):
            pairs.extend(contours(x, y, valid, start, triggers))
    return dict(trace_begin_s=begin, trace_end_s=end, **classify(pairs))
