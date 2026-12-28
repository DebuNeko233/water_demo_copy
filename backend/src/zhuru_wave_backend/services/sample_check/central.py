"""比较同一窗内净峰高相近的正向内弧。仅对原始门控点取值，不在触发间补线。"""

import numpy as np

MAX_ARCS = 128
MAX_ARC_POINTS = 1024


def _sweeps(blocks, center, width, base, height):
    # 每次触发内，从基线中点左侧到右侧取完整正向扫描。微小回跳允许 ADC 量化噪声。
    for x, y, gate in blocks:
        pos = np.flatnonzero(gate)
        if len(pos) < 32:
            continue
        xx = x[pos]
        ends = np.flatnonzero(abs(xx - center) >= .23 * width)
        right = xx[ends] > center
        k = np.flatnonzero(~right[:-1] & right[1:])
        left, stop = ends[k], ends[k + 1]
        count = stop - left
        span = pos[stop] - pos[left]
        keep = (count >= 32) & (count * 1.35 >= span)
        if not np.any(keep):
            continue
        left, stop, span = left[keep], stop[keep], span[keep]
        # 每对端点之间为一个候选。剔除快速回扫、跳点、长消隐和不完整的轮廓。
        edges = np.column_stack((left, stop)).ravel()
        dx = np.diff(xx, append=xx[-1])
        gaps = np.diff(pos, append=pos[-1])
        peak = np.maximum.reduceat(y[pos], edges)[::2] - base
        keep = ((peak >= .32 * height) & (peak <= .65 * height)
                & (np.minimum.reduceat(dx, edges)[::2] > -.04 * width)
                & (np.maximum.reduceat(dx, edges)[::2] < .08 * width)
                & (np.maximum.reduceat(gaps, edges)[::2] < .18 * span))
        for a, b, h in zip(left[keep], stop[keep], peak[keep]):
            # 密采弧仍取原始点，逐弧限制排序计算量；不跨越被门控的缺口插值。
            stride = (b - a) // MAX_ARC_POINTS + 1
            indices = pos[a:b+1:stride]
            yield x[indices], y[indices], h


def _bands(scans, center, width):
    # 左右各五小带及中间九小带，每带至少两个实测点。每个采样点最多属于相邻两带。
    xx, yy, heights = zip(*scans)
    n = len(scans)
    u = (np.concatenate(xx) - center) / width / .0145
    v = np.concatenate(yy)
    ids = np.repeat(np.arange(n), list(map(len, xx)))
    index, volts = [], []
    for target in (np.floor(u), np.floor(u) + 1):
        ok = (abs(u - target) < .9) & (abs(target) <= 12)
        index.append(ids[ok] * 25 + target[ok].astype(int) + 12)
        volts.append(v[ok])
    index, volts = np.concatenate(index), np.concatenate(volts)
    # 按内弧和小带分组求中位数，避免为每个带重复分配整组点。
    values = volts[np.lexsort((volts, index))]
    counts = np.bincount(index, minlength=n * 25)
    keep = counts >= 2
    starts = np.cumsum(counts) - counts
    mid = starts[keep] + counts[keep] // 2
    bands = np.full(n * 25, np.nan)
    bands[keep] = (values[mid] + values[mid - 1 + counts[keep] % 2]) / 2
    bands = bands.reshape(n, 25)
    support = keep.reshape(n, 25)
    valid = ((support[:, :5].sum(axis=1) >= 3) & (support[:, -5:].sum(axis=1) >= 3)
             & (support[:, 8:17].sum(axis=1) >= 7))
    return np.asarray(heights)[valid], np.nanmedian(bands[valid, :5], axis=1), np.nanmedian(bands[valid, -5:], axis=1)


def central_cross(blocks, cfg, out):
    bounds = out.get('baseline_bounds')
    if not cfg.enabled('central_cross') or bounds is None or out['height'] <= 0:
        return False
    center = (bounds[0] + bounds[1]) * .5
    width = bounds[1] - bounds[0]
    if width <= 0:
        return False
    scans = list(_sweeps(blocks, center, width, out['base'], out['height']))
    out['central_cross_candidates'] = len(scans)
    if len(scans) < 8:
        return False
    if len(scans) > MAX_ARCS:
        scans = [scans[i] for i in np.linspace(0, len(scans)-1, MAX_ARCS, dtype=int)]
    heights, left, right = _bands(scans, center, width)
    # 在相同净峰高附近配对。用较弱一侧的高度差，只有左右顺序互换才有强度。
    a, b = np.triu_indices(len(heights), 1)
    scale = (heights[a] + heights[b]) * .5
    comparable = abs(heights[a] - heights[b]) <= .09 * scale
    a, b, scale = a[comparable], b[comparable], scale[comparable]
    n = len(np.unique(np.r_[a, b]))
    if n < 8 or len(a) < 12:
        return False
    dl, dr = left[a] - left[b], right[a] - right[b]
    diff = np.where(dl * dr < 0, np.minimum(abs(dl), abs(dr)), 0.)
    strength = 100 * diff / scale
    crossed = (strength >= cfg.central_cross) & (diff >= 2 * out.get('adc_step', 0))
    share = 100 * float(crossed.mean())
    # 孤立坏弧与许多正常弧相交时，不让它单独触发报警。
    support = np.bincount(np.r_[a[crossed], b[crossed]])
    hit = share >= cfg.central_share and np.count_nonzero(support >= 2) >= 6
    out.update(central_cross_arcs=n, central_cross_pairs=len(a), central_cross_share=share,
               central_cross_p80=float(np.percentile(strength, 80)))
    return cfg.report(out, 'central_cross', share, hit=hit, limit=cfg.central_share)
