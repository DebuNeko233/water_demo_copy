"""原始同步数值检测；固定正常参考，不对每条曲线重新归一化。"""
import csv
import io

import numpy as np

MAX_SAMPLES = 240000
MAX_CSV_CHARS = 12_000_000
FEATURES = {
    'scan_amplitude': ('SCAN 半幅', .05),
    'scan_frequency': ('SCAN 频率', .03),
    'beam_height': ('BEAM 幅值', .08),
    'baseline': ('BEAM 基线', .04),
    'outer_width': ('外轮廓半宽', .06),
    'outer_center': ('外轮廓中心', .04),
    'inner_center': ('内部轮廓偏移', .06),
    'outer_asymmetry': ('外轮廓不对称', .04),
    'inner_asymmetry': ('内部轮廓不对称', .06),
    'ripple': ('平台起伏', .04),
    'direction_gap': ('正反扫位置差', .06),
}


def validate(data, allow_short=False, *, max_samples=MAX_SAMPLES):
    if data.ndim != 2 or data.shape[1] != 3 or not 100 <= len(data) <= max_samples:
        raise ValueError(f'数据须为 time_s,scan,beam 三列，100–{max_samples} 行')
    if not np.isfinite(data).all():
        raise ValueError('数据含 NaN/Inf 或非数值，不能作为正常样本')
    dt = np.diff(data[:, 0])
    if np.any(dt <= 0):
        raise ValueError('time_s 必须严格递增，不允许重复时间戳')
    step = float(np.median(dt))
    if np.max(np.abs(dt - step)) > step * .1 or np.std(dt) / step > .01:
        raise ValueError('时间戳存在缺口或不等间隔，请分段或修复采集数据')
    duration = float(data[-1, 0] - data[0, 0] + step)
    if (duration <= 0 if allow_short else duration < 1) or duration > 120:
        raise ValueError('数据须覆盖 1–120 s；不要省略时间单位换算')
    return 1 / step, duration


def read_csv(text):
    if len(text) > MAX_CSV_CHARS:
        raise ValueError('CSV 超过 12 MB 字符限制')
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff')))
    if next(reader, None) != ['time_s', 'scan', 'beam']:
        raise ValueError('CSV 表头必须为 time_s,scan,beam（秒、SCAN、BEAM）')
    rows = []
    try:
        for row in reader:
            if len(row) != 3 or len(rows) >= MAX_SAMPLES:
                raise ValueError
            rows.append([float(v) for v in row])
    except (ValueError, csv.Error) as exc:
        raise ValueError('CSV 须有三列数值，且不超过 240000 行') from exc
    data = np.array(rows, dtype=float)
    validate(data)
    return data


def write_csv(data):
    output = io.StringIO()
    np.savetxt(output, data, delimiter=',', header='time_s,scan,beam', comments='', fmt='%.10g')
    return output.getvalue()


def turning_points(signal):
    # 滞回确认转折，避免噪声斜率反复换向产生伪周期；保留原始时序索引。
    smooth = np.convolve(np.pad(signal, (2, 2), mode='edge'), np.ones(5) / 5, mode='valid')
    span = float(np.ptp(smooth))
    if span < 1e-9:
        return np.array([], dtype=int)
    threshold = .15 * span
    high = low = 0
    direction = 0
    cuts = []
    for i, value in enumerate(smooth):
        if direction >= 0:
            if value > smooth[high]:
                high = i
            elif smooth[high] - value > threshold:
                cuts.append(high)
                direction, low = -1, i
        if direction <= 0:
            if value < smooth[low]:
                low = i
            elif value - smooth[low] > threshold:
                cuts.append(low)
                direction, high = 1, i
    return np.array(sorted(set(cuts)), dtype=int)


def scale_for(data):
    lo, hi = np.percentile(data[:, 1], [.5, 99.5])
    base, top = np.percentile(data[:, 2], [5, 99])
    if hi - lo <= 1e-8 or top - base <= 1e-8:
        raise ValueError('参考样本没有有效的 SCAN/BEAM 幅值')
    return {'scan_zero': float((hi + lo) / 2), 'scan_half': float((hi - lo) / 2),
            'beam_zero': float(base), 'beam_span': float(top - base)}


def extract_traces(data, scale):
    t, scan, beam = data.T
    cuts = turning_points(scan)
    grid = np.linspace(-1, 1, 201)
    rows = []
    for start, end in zip(cuts[:-1], cuts[1:]):
        if end - start < 25:
            continue
        x = (scan[start:end + 1] - scale['scan_zero']) / scale['scan_half']
        y = (beam[start:end + 1] - scale['beam_zero']) / scale['beam_span']
        direction = 1 if x[-1] > x[0] else -1
        # 每个单调扫描段内插值；不把整份时序按 SCAN 排序。
        order = np.argsort(x)
        xx, yy = x[order], y[order]
        curve = np.interp(grid, xx, yy)
        active = np.flatnonzero(curve > .5)
        width, center, asymmetry, ripple = (float('nan'),) * 4
        if len(active) > 2:
            width = float((grid[active[-1]] - grid[active[0]]) / 2)
            center = float((grid[active[-1]] + grid[active[0]]) / 2)
            aligned = np.interp(grid + center, xx, yy)
            asymmetry = float(np.mean(np.abs(aligned - aligned[::-1])))
            top = curve[(curve > .65) & (np.abs(grid - center) < width - .12)]
            if len(top) > 10:
                ripple = float(np.std(top))
        rows.append({'time_s': float((t[start] + t[end]) / 2 - t[0]),
                     'duration': float(t[end] - t[start]), 'direction': direction,
                     'width': width, 'center': center, 'asymmetry': asymmetry, 'ripple': ripple,
                     'height': float(np.percentile(y, 98)), 'baseline': float(np.percentile(y, 5)),
                     'amplitude': float(np.ptp(x) / 2)})
    return rows


def aggregate(data, scale):
    _, duration = validate(data)
    traces = extract_traces(data, scale)
    result = []

    def percentile(rows, key, q=50):
        values = [r[key] for r in rows if np.isfinite(r[key])]
        return float(np.percentile(values, q)) if values else None

    for index in range(int(np.ceil(duration - 1e-7))):
        rows = [r for r in traces if index <= r['time_s'] < index + 1]
        values = {key: None for key in FEATURES}
        complete = duration - index >= .99
        if len(rows) >= 20:
            values.update(scan_amplitude=percentile(rows, 'amplitude'),
                          scan_frequency=1 / (2 * percentile(rows, 'duration')),
                          beam_height=percentile(rows, 'height', 90), baseline=percentile(rows, 'baseline'))
            valid = [r for r in rows if np.isfinite(r['width']) and r['width'] > .08]
            if len(valid) >= 12:
                cut = percentile(valid, 'width', 75)
                outer = [r for r in valid if r['width'] >= cut]
                inner = [r for r in valid if r['width'] < cut]
                values.update(outer_width=percentile(valid, 'width', 90),
                              outer_center=percentile(outer, 'center'),
                              inner_center=percentile([dict(r, center=abs(r['center'])) for r in inner], 'center', 75),
                              outer_asymmetry=percentile(outer, 'asymmetry'),
                              inner_asymmetry=percentile(inner, 'asymmetry'), ripple=percentile(outer, 'ripple'))
                plus = percentile([r for r in outer if r['direction'] > 0], 'center')
                minus = percentile([r for r in outer if r['direction'] < 0], 'center')
                if plus is not None and minus is not None:
                    values['direction_gap'] = abs(plus - minus)
        result.append({'start_s': float(index), 'end_s': min(index + 1., duration),
                       'complete': complete, 'trace_count': len(rows), 'values': values})
    return result


def calibrate(data, source='imported'):
    scale = scale_for(data)
    windows = aggregate(data, scale)
    valid = [w for w in windows if w['complete'] and all(v is not None for v in w['values'].values())]
    if len(valid) < 4:
        raise ValueError('正常参考至少需要 4 个完整有效的 1 s 窗，包含外部及内部轮廓')
    center, limits = {}, {}
    for key, (_, floor) in FEATURES.items():
        values = np.array([w['values'][key] for w in valid])
        median = float(np.median(values))
        center[key] = median
        limits[key] = max(float(6 * 1.4826 * np.median(abs(values - median))),
                          floor * median if key == 'scan_frequency' else floor)
    return {'source': source, 'scale': scale, 'center': center, 'limits': limits,
            'calibration_windows': len(valid)}


def analyze(data, model):
    if model is None:
        return []
    windows = aggregate(data, model['scale'])
    streak = 0
    for window in windows:
        missing = [k for k, v in window['values'].items() if v is None]
        reasons = [k for k, v in window['values'].items() if v is not None and
                   abs(v - model['center'][k]) > model['limits'][k]]
        if not window['complete']:
            state, streak = 'UNASSESSABLE', 0
        elif reasons:
            streak += 1
            state = 'ALARM' if streak >= 2 else 'SUSPECT'
        else:
            streak = 0
            state = 'UNASSESSABLE' if missing else 'REFERENCE_LIKE'
        window.update(state=state, reasons=reasons, missing_features=missing)
    return windows
