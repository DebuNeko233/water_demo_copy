"""Raw gated envelope measurements. Thresholds are prototype values."""

import itertools

import numpy as np


def profile(x, y, base, height):
    lo, hi = np.percentile(x, [1, 99])
    if hi <= lo or height <= 0:
        return None
    k = np.floor((x - lo) / (hi - lo) * 40).astype(int)
    order = np.argsort(k, kind='stable')
    edges = np.searchsorted(k[order], np.arange(41))
    if np.min(np.diff(edges[12:29])) < 20:
        return None
    yy = y[order]
    return np.array(
        [
            (np.percentile(yy[i:j], 95) - base) / height if j - i >= 20 else np.nan
            for i, j in itertools.pairwise(edges)
        ]
    )


def crossings(z, level):
    """首尾交点按相邻格线性插值。左右都须有两个连续超过该高度的格子。"""
    high = z >= level
    good = np.flatnonzero(high[:-1] & high[1:])
    if not len(good):
        return None
    l, r = good[0], good[-1] + 1
    if l == 0 or r == 39 or r - l < 8 or not np.isfinite(z[l - 1 : r + 2]).all():
        return None
    if z[l - 1] >= level or z[r + 1] >= level:
        return None
    return (float(l - (z[l] - level) / (z[l] - z[l - 1])), float(r + (z[r] - level) / (z[r] - z[r + 1])))


def measurements(z, cfg):
    """沿用中心凹陷。另测局部凹口、两侧坡宽差、左右上部高度差。"""
    if z is None:
        return {}
    left, mid, right = (np.median(z[i : i + 4]) for i in (12, 18, 24))
    depression = float(min(left, right) - mid)
    old = min(left, right) >= 0.65 and depression >= cfg.depression / 100
    # 两个相邻格同时偏低，且凹口两侧各有三格支撑。空格不当作低值。
    notch = 0.0
    for j in range(8, 31) if cfg.enabled('notch') else ():
        if not np.isfinite(z[j - 5 : j + 7]).all():
            continue
        high = min(np.median(z[j - 5 : j - 2]), np.median(z[j + 4 : j + 7]))
        if high >= 0.80:
            notch = max(notch, float(high - max(z[j], z[j + 1])))
    out = {'depression': depression, 'notch': notch, 'flank': None, 'imbalance': None}
    foot, half, head = [crossings(z, h) for h in (0.25, 0.50, 0.80)]
    if cfg.enabled('flank') and foot and half and head:
        width = half[1] - half[0]
        if width >= 14 and head[0] >= foot[0] and head[1] <= foot[1]:
            out['flank'] = abs((head[0] - foot[0]) - (foot[1] - head[1])) / width
    if cfg.enabled('imbalance') and half and half[1] - half[0] >= 14:
        center = sum(half) * 0.5
        radius = (half[1] - half[0]) * 0.5
        offsets = np.linspace(0.3, 0.7, 7) * radius
        a = np.interp(center - offsets, np.arange(40), z)
        b = np.interp(center + offsets, np.arange(40), z)
        if np.isfinite(a + b).all() and max(np.median(a), np.median(b)) >= 0.8:
            out['imbalance'] = float(abs(np.median(a - b)))
    flags = []
    for key in ('depression', 'notch', 'flank', 'imbalance'):
        if not cfg.enabled(key):
            out.pop(key)
        elif out[key] is not None:
            flags.append(cfg.report(out, key, max(0., out[key]) * 100, old if key == 'depression' else None))
    return dict(out, shape_hit=any(flags))
