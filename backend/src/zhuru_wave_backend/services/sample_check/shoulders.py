"""在完整正扫内比较本条平台和两侧肩部，不混合触发或跨越门控缺口。"""
import numpy as np

from ..dual_trace import contours


def _full_rows(blocks, section):
    # 复用已有 50% 截面边界。坐标偏移与 sections._append 保持一致。
    if section is None:
        for x, y, gate in blocks:
            for center, width, i, j in contours(x, y, gate, bounds=True):
                yield x, y, gate, center, width, i, j
        return
    index = start = 0
    for x, y, gate in blocks:
        if gate.sum() < 32:
            continue
        while index < len(section) and section[index][2] < start + len(x):
            center, width, i, j = section[index]
            if start <= i and j < start + len(x):
                yield x, y, gate, center, width, i - start, j - start
            index += 1
        start += len(x)


def shoulder_peaks(blocks, cfg, out, section=None):
    if not cfg.enabled('shoulder'):
        return False
    step = out.get('adc_step', 0.)
    rows = list(_full_rows(blocks, section))
    if len(rows) < 3:
        return False
    # 仅宽轮廓有完整平台。大窗口在时间上均匀取样，避免偏向某一个触发。
    width_min = .80 * np.percentile([r[4] for r in rows], 85)
    rows = [r for r in rows if r[4] >= width_min]
    votes = np.zeros(2, dtype=int)
    count = 0
    for k in np.linspace(0, len(rows) - 1, min(128, len(rows)), dtype=int):
        x, y, gate, center, width, i, j = rows[k]
        if j - i < 18 or not gate[i:j + 1].all():
            continue
        u = (x[i + 1:j] - center) * (2 / width)
        # 三点中值抑制单点毛刺。肩部至少三个连续位置且有实际横向跨度。
        l, m, r = y[i:j - 1], y[i + 1:j], y[i + 2:j + 1]
        v = np.maximum(np.minimum(l, m), np.minimum(np.maximum(l, m), r))
        mid = v[np.abs(u) <= .25]
        if len(mid) < 5:
            continue
        plateau = float(np.median(mid))
        height = plateau - out['base']
        if height < max(.8 * out['height'], 8 * step, .05):
            continue
        high = (v - plateau > max(2.2 * step, cfg.shoulder * .01 * height)) & (np.abs(u) <= .92)
        supported = high[:-2] & high[1:-1] & high[2:] & (u[2:] > u[:-2])
        votes += [np.any(supported & (u[2:] <= -.5)), np.any(supported & (u[:-2] >= .5))]
        count += 1
    if count < 3:
        return False
    out['shoulder_count'] = count
    out['shoulder_votes'] = votes.tolist()
    share = float(votes.max()) * 100 / count
    return cfg.report(out, 'shoulder', share, votes.max() >= 3 and share >= cfg.shoulder_share,
                      limit=cfg.shoulder_share)
