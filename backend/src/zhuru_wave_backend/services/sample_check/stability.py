"""稳定性检查。所有比较均在本次连续的有效工况内完成。"""

from statistics import median

import numpy as np


def rising_slopes(usable, low, high):
    """计算每采样点的电压变化。单个上扫只能来自同一触发内有效样点。"""
    values = []
    span = high - low
    for x, _, valid in usable:
        p = np.flatnonzero(valid)
        if len(p) < 12:
            continue
        z = x[p]
        sides = np.flatnonzero((z <= low + 0.27 * span) | (z >= low + 0.73 * span))
        if len(sides) < 2:
            continue
        right = z[sides] > low + 0.5 * span
        changes = np.flatnonzero(~right[:-1] & right[1:])
        a, b = sides[changes], sides[changes + 1]
        use = b - a >= 7
        if not use.any():
            continue
        a, b = a[use], b[use]
        dt = p[b] - p[a]
        edges = np.column_stack((a, b)).ravel()
        # 末次上扫允许正好结束在最后一个点。补零只是给 reduceat 提供右端点。
        gaps = np.maximum.reduceat(np.diff(p, append=p[-1]), edges)[::2]
        jumps = np.minimum.reduceat(np.diff(z, append=z[-1]), edges)[::2]
        keep = (gaps <= .22 * dt) & (jumps >= -.12 * span)
        values.extend(((z[b[keep]] - z[a[keep]]).astype(float) / dt[keep]).tolist())
    return {'sweep_count': len(values), 'slope': float(median(values)) if len(values) >= 8 else None}


def protrusion(pairs, cfg):
    """窄轮廓与相邻且更宽的一组比较，测量左右端点伸到外侧的比例。"""
    if len(pairs) < 16:
        return None
    c, w = np.asarray(pairs, dtype=float).T
    # 有界抽取，防止高频输入造成二次方的内存或时间增长。
    if len(w) > 384:
        ix = np.linspace(0, len(w) - 1, 384, dtype=int)
        c, w = c[ix], w[ix]
    wide = np.percentile(w, 85)
    inner = np.flatnonzero((w >= 0.32 * wide) & (w <= 0.83 * wide))
    # 一次构造比较掩码，各行独立求两个端点中位数，避免高频窗逐弧 Python 排序。
    # 矩阵两维均不超过 384。无效元素排到末尾，不参与取中间位置。
    use = (w >= w[inner, None] + .06 * wide) & (w <= w[inner, None] + .26 * wide)
    counts = use.sum(axis=1)
    valid = counts >= 3
    if np.count_nonzero(valid) < 4:
        return None
    inner, counts, use = inner[valid], counts[valid], use[valid]
    row = np.arange(len(inner))

    def medians(values):
        ordered = np.sort(np.where(use, values, np.inf), axis=1)
        return (ordered[row, (counts - 1) // 2] + ordered[row, counts // 2]) * .5

    left, right = medians(c - .5*w), medians(c + .5*w)
    extra = np.maximum(left - c[inner] + .5*w[inner], c[inner] + .5*w[inner] - right)
    count = np.count_nonzero(extra / wide >= cfg.protrusion / 100)
    return float(count / len(inner)) if count >= 3 else 0.0


def shifted_inner(levels, cfg):
    """独立检查窄轮廓的持续偏移，不受外伸检测开关影响。"""
    offsets = []
    for pairs in levels:
        if len(pairs) < 16:
            return None
        c, w = np.asarray(pairs, dtype=float).T
        wide = np.percentile(w, 85)
        inner = c[(w >= 0.35 * wide) & (w <= 0.75 * wide)]
        outer = c[(w >= 0.90 * wide) & (w <= 1.10 * wide)]
        if min(len(inner), len(outer)) < 8:
            return None
        center = np.median(outer)
        if np.percentile(np.abs(outer - center), 80) > 0.03 * wide:
            return None
        delta = (inner - center) * 100 / wide
        offset = np.median(delta)
        if np.mean(np.sign(offset) * delta >= cfg.inner_shift) < 0.80:
            return 0.
        offsets.append(offset)
    if np.ptp(offsets) > 0.20 * np.min(np.abs(offsets)):
        return 0.
    return float(np.min(np.abs(offsets)))


def nesting(levels, cfg):
    scores = [protrusion(p, cfg) for p in levels] if cfg.enabled('protrusion') else []
    supported = sorted((x for x in scores if x is not None), reverse=True)
    score = supported[1] if len(supported) >= 2 else None
    out = {}
    extended = False
    if cfg.enabled('protrusion'):
        out.update(nest30=scores[0], nest50=scores[1], nest70=scores[2], nest_score=score)
        if score is not None:
            extended = cfg.report(out, 'protrusion', score * 100, limit=cfg.nesting)
    moved = False
    if cfg.enabled('inner_shift'):
        offset = shifted_inner(levels, cfg)
        if offset is not None:
            moved = cfg.report(out, 'inner_shift', offset)
        out['inner_shift_hit'] = moved
    out['nest_hit'] = extended or moved
    return out


class Stability:
    """本片建立标量锚点，不保存波形模板。无效窗或换片会打断比较。"""

    def __init__(self, limits):
        self.limits = limits
        self.reset()

    def reset(self):
        self.startup = []
        self.recent = []
        self.anchor = None

    def compatible(self, previous, current, step):
        base, height, span, slope = previous
        limit = max(self.limits.base_drop * max(height, current[1]) / 100, 3 * step)
        return (
            (not self.limits.decides('base_drop') or abs(current[0] - base) < limit)
            and (not self.limits.decides('scan_span') or abs(current[2] / span - 1) < self.limits.scan_span / 100)
            and (not self.limits.decides('scan_speed') or not slope or not current[3] or abs(current[3] / slope - 1) < self.limits.scan_speed / 100)
        )

    def check(self, row, phase, hit):
        if phase != 'measuring' or hit is None:
            self.reset()
            return hit
        if row['quality'] != 'ok' or 'base' not in row:
            return hit
        value = (row['base'], row['height'], row['scan_span'], row.get('slope'))
        if self.anchor is None:
            if hit or row['height'] <= 0:
                self.startup.clear()
                return hit
            # 首两窗不一致时保留最新一窗，不能把瞬态与稳态取平均当基准。
            if self.startup and not self.compatible(self.startup[-1], value, row.get('adc_step', 0)):
                self.startup = [value]
                return None
            self.startup.append(value)
            if len(self.startup) == 2:
                self.anchor = self.combine(self.startup)
            return hit
        base, height, span, slope = self.anchor
        delta = max(0.0, base - value[0])
        speed = abs(value[3] / slope - 1) if value[3] and slope else None
        error = abs(value[2] / span - 1)
        limit = max(self.limits.base_drop * height / 100, 3 * row.get('adc_step', 0))
        cfg = self.limits
        flags = []
        if cfg.enabled('base_drop'):
            row.update(drop_v=delta, drop_limit_v=limit)
            flags.append(cfg.report(row, 'base_drop', delta, limit=limit))
        if cfg.enabled('scan_span'):
            row['span_change'] = error
            flags.append(cfg.report(row, 'scan_span', error * 100))
        if cfg.enabled('scan_speed') and speed is not None:
            row['speed_change'] = speed
            flags.append(cfg.report(row, 'scan_speed', speed * 100))
        if cfg.enabled('top_shift'):
            flags.append(cfg.report(row, 'top_shift', abs(value[1] / height - 1) * 100))
        alarm = row['stability_hit'] = any(flags)
        if hit or alarm:
            self.recent.clear()
        else:
            self.recent = (self.recent + [value])[-3:]
            if len(self.recent) == 3:
                new = self.combine(self.recent)
                # 基线只允许在持续上移时重新建立，防止小步下漂被吸收。
                anchor_limit = limit if cfg.decides('base_drop') else max(.08 * height, 3 * row.get('adc_step', 0))
                if min(v[0] for v in self.recent) > base + anchor_limit:
                    base, height = new[:2]
                self.anchor = (base, height, span, slope or new[3])
        return bool(hit or alarm)

    @staticmethod
    def combine(values):
        slopes = [v[3] for v in values if v[3]]
        return tuple(median(v[i] for v in values) for i in range(3)) + (
            median(slopes) if slopes else None,
        )
