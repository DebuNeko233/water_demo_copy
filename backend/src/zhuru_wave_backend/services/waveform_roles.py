"""七区分工：外侧扩展保护区、两侧包络、顶部包络；按传入的当前帧区域提取轮廓。"""
import numpy as np

PROFILE_BINS = 16


def _bins(values, outer=False):
    # 与 array_split 相同，余数分给前几格。一次排序代替逐格调用分位数。
    n, extra = divmod(len(values), PROFILE_BINS)
    cut = extra * (n + 1)
    rows = np.full((PROFILE_BINS, n + 1), np.nan)
    rows[:extra] = values[:cut].reshape(extra, n + 1)
    rows[extra:, :n] = values[cut:].reshape(PROFILE_BINS - extra, n)
    rows[~np.isfinite(rows)] = np.nan
    rows.sort(axis=1)
    count = np.isfinite(rows).sum(axis=1)
    # 侧边跟踪用 P90，其他轮廓取中位数。保持原有线性插值和空格语义。
    pos = np.maximum(0, count - 1) * (.9 if outer else .5)
    lo = pos.astype(np.intp)
    idx = np.arange(PROFILE_BINS)
    a, b = rows[idx, lo], rows[idx, np.ceil(pos).astype(np.intp)]
    f = pos - lo
    result = np.where(f < .5, a + (b-a)*f, b - (b-a)*(1-f))
    return [v if n else None for n, v in zip(count, result.tolist())]


def role_features(masks, max_fill=.90, exclude_bottom=True, aligned=False, side_rows=None):
    profiles, coverage, expansion = [], [], []
    for n in (1, 2):
        mask = masks[n]
        # 旧框覆盖基线时保留排除带；框本身已在基线上方时，使用整个可见区域。
        active = mask[:max(1, int(mask.shape[0]*(.85 if exclude_bottom else 1.)))]
        expansion.append(int(active.sum()))
    for n in (3, 4, 5, 6):
        mask = masks[n]
        if n in (3, 4):
            mask = mask[:max(1, int(mask.shape[0]*(.85 if exclude_bottom else 1.)))]
            if n == 3:
                mask = np.fliplr(mask)
            # 以中心为零，逐行取离中心最远的绿色边缘；忽略内部正常生长曲线。
            seen = mask.any(axis=1)
            values = mask.shape[1]-1-np.argmax(mask[:, ::-1], axis=1).astype(float)
        else:
            # 逐列最上边缘；可以发现顶端整体升降、倾斜、凹陷及纹波。
            seen = mask.any(axis=0)
            values = np.argmax(mask, axis=0).astype(float)
        values[~seen] = np.nan
        valid = float(seen.mean()) if mask.mean() <= max_fill else 0.
        if side_rows is not None and n in (3, 4):
            # 轮廓比较保留相对高度，落在侧框下沿之外的分段留空。
            values = values[:side_rows]
            if side_rows > len(values):
                values = np.pad(values, (0, side_rows - len(values)), constant_values=np.nan)
        binned = _bins(values, outer=aligned and n in (3, 4))
        profiles.append(binned)
        bin_coverage = sum(v is not None for v in binned)/PROFILE_BINS
        # 实测 ADC 档位会留下等距空行。跟随模式以有数据的高度区间为准，
        # 同时要求有足够的原始行，避免把少数水平线判断为完整侧面。
        if aligned and n in (3, 4) and valid >= .35:
            coverage.append(bin_coverage)
        else:
            coverage.append(min(valid, bin_coverage))
    return {'expansion_pixels': expansion, 'profiles': profiles, 'coverage': coverage}


def judge_contours(features, settings):
    scores = [None]*4
    bad = []
    invalid = [n+3 for n, c in enumerate(features['coverage']) if c < .6]
    if not settings.role_reference:
        return scores, bad, invalid, 'REFERENCE_REQUIRED'
    # 全部侧边和顶端都消失时无法辨识波形，不把只有基线的输入当作正常。
    if len(invalid) == 4:
        return scores, bad, invalid, 'INVALID_TRACE'
    for j, (values, reference) in enumerate(zip(features['profiles'], settings.role_reference)):
        if j+3 in invalid:
            # 有其它部位提供有效证据时，局部轮廓消失本身就是局部异常。
            bad.append(j+3)
            continue
        values = np.array([np.nan if v is None else v for v in values])
        # 窄顶框两端可一直为空。固定空格无位置参考，不伪造高度，也不逐帧缩放。
        known = np.array([r is not None for r in reference])
        low, high = np.array([r if r is not None else (np.nan, np.nan) for r in reference]).T
        missing = known & ~np.isfinite(values)
        # 顶部局部凹陷会掉出窄顶框，不能只对仍能看到的格子计算误差。
        crown_gap = (settings.height_anchor is not None and j >= 2
                     and np.any(missing[1:] & missing[:-1]))
        if crown_gap or np.isfinite(values[known]).sum() < .6*known.sum():
            bad.append(j+3)
            invalid.append(j+3)
            continue
        excess = np.maximum(np.maximum(low-values, values-high), 0)
        error = float(np.nanquantile(excess, .9))
        scores[j] = error
        threshold = settings.side_error_px if j < 2 else settings.top_error_px
        if error > threshold:
            bad.append(j+3)
    return scores, sorted(set(bad)), invalid, ''


def learn_role_reference(features):
    """仅供已确认正常的帧调用；包络16格，各格保留正常观测的上下界。"""
    if not features or any(min(f['coverage']) < .6 for f in features):
        raise ValueError('需要有效的两侧和顶端正常样本')
    values = np.array([[[np.nan if v is None else v for v in p] for p in f['profiles']]
                       for f in features], dtype=float)
    reference = []
    for j in range(4):
        bins = []
        for k in range(PROFILE_BINS):
            observed = values[:, j, k]
            observed = observed[np.isfinite(observed)]
            bins.append((float(observed.min()), float(observed.max())) if observed.size else None)
        if sum(r is not None for r in bins) < .6*PROFILE_BINS:
            raise ValueError('正常轮廓覆盖不足，请调整区域')
        reference.append(tuple(bins))
    return tuple(reference)


def judge_roles(features, settings):
    """旧离线标定工具的六区接口，复用线上外扩和轮廓判据。"""
    from .waveform_algorithms import expansion

    outer = expansion({'features': features}, settings)
    scores, bad, invalid, reason = judge_contours(features, settings)
    return [*outer.scores, *scores], [*outer.hits, *bad], invalid, reason
