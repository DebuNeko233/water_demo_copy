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
        for i in changes:
            a, b = sides[i], sides[i + 1]
            if b - a < 7:
                continue
            dt = p[b] - p[a]
            if np.max(np.diff(p[a : b + 1])) > 0.22 * dt or np.min(np.diff(z[a : b + 1])) < -0.12 * span:
                continue
            values.append(float(z[b] - z[a]) / dt)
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
    votes = []
    for j in inner:
        use = (w >= w[j] + 0.06 * wide) & (w <= w[j] + 0.26 * wide)
        if use.sum() < 3:
            continue
        # 以较宽组的左右边界中位数为包络，避免一条孤立轨迹影响所有判断。
        left = median(c[use] - 0.5 * w[use])
        right = median(c[use] + 0.5 * w[use])
        extra = max(left - c[j] + 0.5 * w[j], c[j] + 0.5 * w[j] - right)
        outside = extra / wide >= cfg.protrusion / 100
        votes.append(outside)
    if len(votes) < 4:
        return None
    count = sum(votes)
    return float(count / len(votes)) if count >= 3 else 0.0


def shifted_inner(levels, cfg):
    """外伸票不足时，检查各高度窄轮廓是否相对稳定的宽轮廓整体偏向同一侧。"""
    offsets = []
    for pairs in levels:
        if len(pairs) < 16:
            return False
        c, w = np.asarray(pairs, dtype=float).T
        wide = np.percentile(w, 85)
        inner = c[(w >= 0.35 * wide) & (w <= 0.75 * wide)]
        outer = c[(w >= 0.90 * wide) & (w <= 1.10 * wide)]
        if min(len(inner), len(outer)) < 8:
            return False
        center = np.median(outer)
        if np.percentile(np.abs(outer - center), 80) > 0.03 * wide:
            return False
        delta = inner - center
        offset = np.median(delta)
        limit = max(0.08, 3 * cfg.protrusion / 100) * wide
        if np.mean(np.sign(offset) * delta >= limit) < 0.80:
            return False
        offsets.append(offset)
    return bool(np.ptp(offsets) <= 0.20 * np.min(np.abs(offsets)))


def nesting(levels, cfg):
    scores = [protrusion(p, cfg) for p in levels]
    supported = sorted((x for x in scores if x is not None), reverse=True)
    score = supported[1] if len(supported) >= 2 else None
    threshold = cfg.nesting / 100
    shifted = score is not None and threshold / 2 <= score < threshold and shifted_inner(levels, cfg)
    return {
        'nest30': scores[0],
        'nest50': scores[1],
        'nest70': scores[2],
        'nest_score': score,
        'inner_shift_hit': shifted,
        'nest_hit': shifted or (score is not None and score >= threshold),
    }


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
            abs(current[0] - base) < limit
            and abs(current[2] / span - 1) < self.limits.scan_span / 100
            and (not slope or not current[3] or abs(current[3] / slope - 1) < self.limits.scan_speed / 100)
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
        alarm = bool(
            delta >= limit
            or error >= self.limits.scan_span / 100
            or (speed is not None and speed >= self.limits.scan_speed / 100)
        )
        row.update(
            drop_v=delta, drop_limit_v=limit, span_change=error, speed_change=speed, stability_hit=alarm
        )
        if hit or alarm:
            self.recent.clear()
        else:
            self.recent = (self.recent + [value])[-3:]
            if len(self.recent) == 3:
                new = self.combine(self.recent)
                # 基线只允许在持续上移时重新建立，防止小步下漂被吸收。
                if min(v[0] for v in self.recent) > base + limit:
                    base, height = new[:2]
                self.anchor = (base, height, span, slope or new[3])
        return bool(hit or alarm)

    @staticmethod
    def combine(values):
        slopes = [v[3] for v in values if v[3]]
        return tuple(median(v[i] for v in values) for i in range(3)) + (
            median(slopes) if slopes else None,
        )
