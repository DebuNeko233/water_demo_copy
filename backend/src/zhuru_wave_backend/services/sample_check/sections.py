"""同一批同步样点只提取一次截面。用采样区间匹配同一扫描，禁止按轮廓序号拼接。"""
import numpy as np

from ..dual_trace import contours
from ..point_tracking import center_offset


# 每窗只保留有限数量的交点。超过预算时用完整样点重算，绝不截短后判定。
MAX_CACHED_POINTS = 32768
MAX_PREPARE_SAMPLES = 32768


def _empty(cfg):
    heights = cfg.sections if cfg.enabled('inner_cross') or cfg.enabled('dispersion') else cfg.core
    return {h: [] for h in heights}


def _append(points, axes, start, bounds, triggers=None):
    x, y, valid = axes
    # 保持旧版索引语义：被跳过的短块不计入后续交点偏移。
    if valid.sum() < 32:
        return start
    scale = np.percentile(y[valid], [5, 95])
    for h, rows in points.items():
        rows.extend(contours(x, y, valid, start, triggers, fraction=h / 100, bounds=bounds, scale=scale))
    return start + len(x)


def extract(blocks, cfg, *, triggers=None):
    points = _empty(cfg)
    start = 0
    for axes in blocks:
        start = _append(points, axes, start, cfg.enabled('inner_cross'), triggers)
    return points


class TriggerSections:
    """只在独立触发完整到达后提取，生命周期与所属秒窗相同。"""

    def __init__(self, cfg):
        self.points = _empty(cfg)
        self.bounds = cfg.enabled('inner_cross')
        self.length = 0

    def add(self, axes):
        if self.points is None:
            return
        x, y, _ = axes
        # 大型导入块走整窗路径，避免为一个触发预分配过多交点。非有限值由质量检查处理。
        if len(x) > MAX_PREPARE_SAMPLES or not (np.isfinite(x).all() and np.isfinite(y).all()):
            self.points = None
            return
        self.length = _append(self.points, axes, self.length, self.bounds)
        if sum(map(len, self.points.values())) > MAX_CACHED_POINTS:
            self.points = None

    def merge(self, other):
        # 只平移后窗的时间边界，电压交点与每块局部幅度保持不变。
        if (self.points is None or other.points is None or
                sum(map(len, self.points.values())) + sum(map(len, other.points.values())) > MAX_CACHED_POINTS):
            self.points = None
            return
        for h, rows in other.points.items():
            if self.bounds:
                self.points[h].extend((c, w, a + self.length, b + self.length) for c, w, a, b in rows)
            else:
                self.points[h].extend(rows)
        self.length += other.length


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
    shift = center_offset(centers, out.get('baseline_bounds'))
    if shift is not None and cfg.enabled('center'):
        out['center_offset_pct'] = shift
    flags = [
        cfg.report(out, 'center', abs(shift) if shift is not None else None),
        cfg.report(out, 'symmetry', np.ptp(centers) * 2 * scale),
        cfg.report(out, 'left_expansion', max(0, mid - np.median(left)) * scale),
        cfg.report(out, 'right_expansion', max(0, np.median(right) - mid) * scale),
    ]
    return any(flags)
