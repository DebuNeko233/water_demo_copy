"""同一批同步样点只提取一次截面。用采样区间匹配同一扫描，禁止按轮廓序号拼接。"""
import numpy as np

from ..dual_trace import contours


def extract(blocks, cfg, *, triggers=None):
    need_cross = cfg.enabled('inner_cross')
    heights = cfg.sections if need_cross or cfg.enabled('dispersion') else cfg.core
    points = {h: [] for h in heights}
    start = 0
    for x, y, valid in blocks:
        if valid.sum() < 32:
            continue
        scale = np.percentile(y[valid], [5, 95])
        for h in heights:
            points[h].extend(contours(x, y, valid, start, triggers, fraction=h / 100, bounds=need_cross, scale=scale))
        start += len(x)
    return points


def pairs_only(points):
    return {h: [p[:2] for p in rows] for h, rows in points.items()}


def inner_cross(points, cfg, scan_step, out):
    """同侧端点在不同高度反序。每条轨迹每侧最多一票，剔除融合、相切及单点穿越。"""
    mid = cfg.core[1]
    if not cfg.enabled('inner_cross') or len(points[mid]) < 16:
        return False
    ref = np.asarray(points[mid])
    wide = np.percentile(ref[:, 1], 85)
    if wide <= 0 or wide < 12 * scan_step:
        return False
    inner = ref[(ref[:, 1] >= .25 * wide) & (ref[:, 1] < .85 * wide)]
    if len(inner) < 4:
        return False
    # 控制稠密窗内的比较规模。保留宽度相近的相邻内轨做局部比较。
    if len(inner) > 256:
        inner = inner[np.linspace(0, len(inner)-1, 256, dtype=int)]
    inner = inner[np.argsort(inner[:, 1], kind='stable')]
    edges = np.full((len(inner), len(points), 2), np.nan)
    for col, (h, rows) in enumerate(points.items()):
        if not rows:
            continue
        r = np.asarray(rows)
        # 只允许一对一、互相重叠的时间区间。存在分裂或合并时丢弃不确定的对应。
        first = np.searchsorted(r[:, 3], inner[:, 2], side='right')
        last = np.searchsorted(r[:, 2], inner[:, 3], side='left')
        a = np.flatnonzero(last == first + 1)
        b = first[a]
        unique = (np.searchsorted(ref[:, 2], r[b, 3], side='left')
                  - np.searchsorted(ref[:, 3], r[b, 2], side='right')) == 1
        a, b = a[unique], b[unique]
        edges[a, col, 0] = r[b, 0] - r[b, 1] / 2
        edges[a, col, 1] = r[b, 0] + r[b, 1] / 2
    # 三截面预设只有两端可作对照，密集配置要求交叉前后各两层支持。
    support = 2 if len(points) >= 4 else 1
    margin = max(cfg.inner_cross / 100 * wide, 3 * scan_step)
    i, j = np.triu_indices(len(inner), k=1)
    near = inner[j, 1] - inner[i, 1] <= .25 * wide
    i, j = i[near], j[near]
    delta = edges[i] - edges[j]
    valid = np.isfinite(delta[:, :, 0]).sum(axis=1) >= max(3, support * 2)
    compared = np.unique(np.r_[i[valid], j[valid]])
    if len(compared) < 4:
        return False
    reverse = ((delta >= margin).sum(axis=1) >= support) & ((delta <= -margin).sum(axis=1) >= support)
    scores = []
    for side in range(2):
        matches = valid & reverse[:, side]
        # 一条孤立坏轨迹不能把所有与它相交的正常轨迹都计为异常。
        counts = np.bincount(np.r_[i[matches], j[matches]], minlength=len(inner))
        votes = np.count_nonzero(counts >= 2)
        scores.append(100 * votes / len(compared) if votes >= 3 else 0.)
    out['cross_levels'] = [s / cfg.cross_share for s in scores]
    return cfg.report(out, 'inner_cross', max(scores), limit=cfg.cross_share)


def geometry(levels, cfg, lo, hi, out):
    """从同向宽轮廓的两侧位置测量中心、对称性和外扩。"""
    centers, left, right = [], [], []
    for pairs in levels:
        if len(pairs) < 8:
            continue
        c, w = np.asarray(pairs).T
        wide = np.percentile(w, 85)
        use = (w >= .90 * wide) & (w <= 1.10 * wide)
        if use.sum() < 4 or wide <= 0:
            continue
        centers.append(float(np.median(c[use])))
        left.append(float(np.median((c - w/2)[use])))
        right.append(float(np.median((c + w/2)[use])))
    if len(centers) < 2 or hi <= lo:
        return False
    mid, scale = (hi + lo) / 2, 100 / (hi - lo)
    flags = [
        cfg.report(out, 'center', abs(np.median(centers) - mid) * scale),
        cfg.report(out, 'symmetry', np.ptp(centers) * 2 * scale),
        cfg.report(out, 'left_expansion', max(0, mid - np.median(left)) * scale),
        cfg.report(out, 'right_expansion', max(0, np.median(right) - mid) * scale),
    ]
    return any(flags)
