"""横向多轨迹辅助诊断。保留轮廓出现顺序，不改变七区报警和时间连续性。"""
import numpy as np


def contours(x, y, valid, start=0, triggers=None, *, fraction=.5, bounds=False, scale=None):
    """返回同方向完整轮廓的中心和宽度。只允许同一触发内的小间隙。"""
    return contour_levels(x, y, valid, start, triggers, (fraction,), bounds=bounds, scale=scale)[0]


def contour_levels(x, y, valid, start, triggers, fractions, *, bounds=False, scale=None):
    """同一触发内批量提取多个高度，返回顺序与 fractions 一致。"""
    rows = [[] for _ in fractions]
    gate = np.flatnonzero(valid)
    if len(gate) < 32:
        return rows
    signal = y[gate]
    base, top = np.percentile(signal, [5, 95]) if scale is None else scale
    height = top - base
    if height <= 1e-7:
        return rows
    # 上下滞回带消除门限附近来回翻转。各高度共享门控后的实际采样索引。
    levels = np.asarray(fractions, dtype=float)
    dtype = np.result_type(y, base)
    low = (base + (levels - .1) * height).astype(dtype)
    high = (base + (levels + .1) * height).astype(dtype)
    targets = (base + levels * height).astype(dtype)
    if len(levels) == 1:
        # 长连续录制逐层计算，不为单层复制门控索引。
        order = np.flatnonzero((signal <= low[0]) | (signal >= high[0]))
        pos = gate[order]
        state = signal[order] >= high[0]
    else:
        upper = signal >= high[:, None]
        order = np.flatnonzero((signal <= low[:, None]) | upper)
        pos = np.tile(gate, len(levels))[order]
        state = upper.ravel()[order]
    changes = np.flatnonzero(state[1:] != state[:-1])
    if len(changes) < 2:
        return rows
    if state[0]:
        changes = changes[1:]
    changes = changes[:len(changes)//2*2]
    if not len(changes):
        return rows
    a, b = pos[changes], pos[changes+1]
    left, right = a[::2], b[1::2]
    # 展平后，相邻高度的首尾也可能发生翻转。只接受从左端到右端都在同一行的完整轮廓。
    band = order[changes[::2]] // len(gate)
    ok = band == order[changes[1::2]+1] // len(gate)
    ok &= changes[1::2]-changes[::2] >= 8
    if triggers is not None:
        ends = triggers[:, 0]+triggers[:, 1]
        ok &= ends.searchsorted(left.astype('uint64')+start, 'right') == ends.searchsorted(
            right.astype('uint64')+start, 'right')
    span = x[right]-x[left]
    ok &= span > .20*float(np.ptp(x[gate]))
    mid = pos[(changes[::2]+changes[1::2]+1)//2]
    ok &= (x[mid] > x[left]+.15*span) & (x[mid] < x[right]-.15*span)
    # 拒绝长消隐和明显回扫。间隔始终以原始索引计算，避免把两个半幅拼在一起。
    max_gap = np.maximum.reduceat(np.diff(pos), changes)[::2]
    ok &= max_gap <= .22*(right-left)
    backstep = np.maximum.reduceat(-np.diff(x[pos]), changes)[::2]
    ok &= backstep <= .15*span
    sel = np.repeat(ok, 2)
    a, b = a[sel], b[sel]
    band = band[ok]
    target = np.repeat(targets[band], 2)
    cross = x[a] + (x[b]-x[a])*(target-y[a])/(y[b]-y[a])
    widths = cross[1::2]-cross[::2]
    centers = (cross[::2]+cross[1::2])*.5
    if bounds:
        values = zip(centers, widths, start+left[ok], start+right[ok])
    else:
        values = zip(centers, widths)
    for index, row in zip(band, values):
        if row[1] > 0:
            rows[index].append(row)
    return rows


def _initial_centers(center, groups, minimum):
    if groups == 2:
        yield np.percentile(center, [15, 85])
        return
    # 等频起点适合各组均衡的情况。较小的组可能被跳过，再试按大间隙切分。
    yield np.quantile(center, (np.arange(groups)+.5)/groups)
    ordered = np.sort(center)
    cuts = [0, len(center)]
    for i in np.argsort(-np.diff(ordered)) + 1:
        if all(abs(i-j) >= minimum for j in cuts):
            cuts.append(i)
            if len(cuts) == groups+1:
                parts = np.split(ordered, sorted(cuts[2:]))
                yield np.array([np.median(part) for part in parts])
                return


def _fit(center, centers, minimum):
    for _ in range(12):
        mid = (centers[:-1]+centers[1:])*.5
        label = np.searchsorted(mid, center)
        sizes = np.bincount(label, minlength=len(centers))
        if sizes.min() < minimum:
            return
        updated = np.array([np.median(center[label == i]) for i in range(len(centers))])
        if np.array_equal(updated, centers):
            return centers, label, sizes
        centers = updated


def _evidence(center, width, typical, centers, label, sizes, min_gap, fine):
    groups = len(centers)
    gaps = np.diff(centers)
    if gaps.min() < min_gap or np.ptp(centers) > .35*typical:
        return
    # 各组以距离最近的邻居为准，避免远端组掩盖中间两组的混叠。
    local = np.minimum(np.r_[gaps[0], gaps], np.r_[gaps, gaps[-1]])
    residual = np.abs(center-centers[label])/local[label]
    spread = max(np.percentile(residual[label == i], 80) for i in range(groups))
    # 小样本中随机散点也容易留下空隙，需同时要求更紧的组内分布和空谷。
    if fine:
        # 只在三个高度和三个时段都能复现双轨时使用该组内容差。
        limit, max_valley = .27, .08
    elif len(center) < 100:
        limit, max_valley = .14, 0.
    elif groups == 2:
        limit, max_valley = .30, .12
    else:
        limit, max_valley = .35, .15
    if spread > limit:
        return
    widths = [np.median(width[label == i]) for i in range(groups)]
    if np.ptp(widths) > .12*typical:
        return
    valley = max(np.count_nonzero(np.abs(center-(centers[i]+gap/2)) < .15*gap)
                 / (sizes[i]+sizes[i+1]) for i, gap in enumerate(gaps))
    if valley > max_valley:
        return

    # 排除模糊点后按采集顺序计数，每组至少回访一次，避免一段孤立平台。
    core = np.where(residual <= limit, label, -1)
    ordered = core[core >= 0]
    runs = ordered[np.r_[True, ordered[1:] != ordered[:-1]]]
    if len(runs) < 5 or np.bincount(runs, minlength=groups).min() < 2:
        return
    # 平滑摆动也可能在转折处聚集，不能靠跳过所有过渡点造出反复切换。
    direct = (core[1:] >= 0) & (core[:-1] >= 0) & (core[1:] != core[:-1])
    if np.count_nonzero(direct) < .25*(len(runs)-1):
        return
    # 按可比轮廓序号三等分，检查各段是否都能独立观察到全部组。
    repeats = sum(len(np.unique(part[part >= 0])) == groups for part in np.array_split(core, 3))
    if fine and (repeats != 3 or len(runs) < 6):
        return
    if repeats == 3 and sizes.min() >= 12 and spread <= .20 and valley <= .05:
        grade = 'high'
    elif repeats >= 2 and sizes.min() >= 5 and spread <= .30 and valley <= .12:
        grade = 'medium'
    else:
        grade = 'low'
    return dict(trace_state='candidate', trace_groups=groups, trace_centers=centers.tolist(),
                trace_shares=(sizes/len(center)).tolist(), trace_gaps=gaps.tolist(),
                trace_gap=float(gaps.min()), trace_fraction=float(sizes.min()/len(center)),
                trace_switches=len(runs)-1, trace_repeats=repeats, trace_confidence=grade)


def classify(pairs, *, fine_step=None, dual=.025, multiple=.025, fine_gap=.0125):
    """返回可分辨的重复中心组，仅作为复核证据。"""
    report = dict(trace_state='insufficient', trace_count=0, trace_gap=None,
                  trace_fraction=None, trace_switches=None, trace_groups=0,
                  trace_centers=[], trace_shares=[], trace_gaps=[],
                  trace_repeats=None, trace_confidence=None)
    if not len(pairs):
        return report
    center, width = np.asarray(pairs, dtype=float).T
    typical = np.percentile(width, 85)
    use = (width >= .80*typical) & (width <= 1.2*typical)
    center, width = center[use], width[use]
    n = len(center)
    report['trace_count'] = n
    fine = fine_step is not None
    if n < (24 if fine else 16):
        return report
    report['trace_state'] = 'no_evidence'
    for groups in ((2,) if fine else (4, 3, 2)):
        min_gap = max(fine_gap*typical, 3*fine_step) if fine else (dual if groups == 2 else multiple)*typical
        if np.ptp(center) < (groups-1)*min_gap:
            continue
        minimum = max(6 if fine else 3, int(np.ceil((.20 if groups == 2 else .10)*n)))
        for initial in _initial_centers(center, groups, minimum):
            fit = _fit(center, initial, minimum)
            if fit is not None:
                evidence = _evidence(center, width, typical, *fit, min_gap, fine)
                if evidence:
                    return {**report, **evidence}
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
