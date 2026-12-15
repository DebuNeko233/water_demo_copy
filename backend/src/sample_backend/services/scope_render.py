"""回放展示专用栅格。不把画面、抽稀值或余辉送入检测器。"""

import base64

import cv2
import numpy as np

from .collector_csv import CHANNELS

COLORS = [(85, 214, 255), (241, 220, 66), (171, 108, 255), (136, 227, 96)]
LEFT, RIGHT, TOP, BOTTOM = 89, 1073, 28, 472


def scale(values):
    low, high = float(values.min()), float(values.max())
    margin = (high - low) * 0.06 if high > low else max(0.01, abs(low) * 0.1)
    return low - margin, high + margin


def label(img, text, point, color=(170, 184, 195)):
    cv2.putText(img, text, point, cv2.FONT_HERSHEY_SIMPLEX, 0.43, color, 1, cv2.LINE_AA)


def lines(img, xy, color, boundaries, dots=False):
    if not len(xy):
        return
    if dots or len(boundaries) > 2048:
        img[xy[:, 1], xy[:, 0]] = color
        return
    # 每段独立画线，不跨窗口补出不存在的回扫轨迹。
    pieces = np.split(xy, boundaries)
    cv2.polylines(img, pieces, False, color, 1, cv2.LINE_AA)
    for part in pieces:
        if len(part) == 1:
            img[part[0, 1], part[0, 0]] = color


def render(window, req, *, evidence=None):
    samples, channels, rate, triggers, first, cuts, demo = window
    data = samples.astype(np.float64)
    n = len(data)
    img = np.full((522, 1112, 3), (28, 20, 12), np.uint8)
    for x in np.linspace(LEFT, RIGHT, 11, dtype=int):
        cv2.line(img, (x, TOP), (x, BOTTOM), (53, 43, 27))
    for y in np.linspace(TOP, BOTTOM, 9, dtype=int):
        cv2.line(img, (LEFT, y), (RIGHT, y), (53, 43, 27))
    dots = not demo and triggers is None
    if req.mode in ('split', 'overlay'):
        cols = [channels.index(ch) for ch in req.channels]
        if not cols or len(set(cols)) != len(cols):
            raise ValueError('请勾选不同通道')
        band = (BOTTOM - TOP) // len(cols) if req.mode == 'split' else BOTTOM - TOP
        shared = scale(data[:, cols]) if req.mode == 'overlay' else None
        for j, col in enumerate(cols):
            top = TOP + (band * j if req.mode == 'split' else 0)
            signal = data[:, col]
            lo, hi = shared or scale(signal)
            color = COLORS[CHANNELS.index(channels[col])]
            label(
                img,
                ('SCAN', 'BEAM')[col] if evidence else 'CH' + str(CHANNELS.index(channels[col]) + 1),
                (LEFT + 14 + j * 105, 19),
                color,
            )
            if not j or not shared:
                label(img, f'{hi:.4g}', (5, top + 14))
                label(img, f'{lo:.4g}', (5, top + band - 4))
            y = np.rint(top + band * (hi - signal) / (hi - lo)).astype('i4')
            if n > 2 * (RIGHT - LEFT):
                # 每像素列保留最小值和最大值，单样点尖峰仍可见。
                # 同一时间列里的独立触发必须单独统计，避免画出虚假的跨窗竖线。
                column = np.arange(n) * (RIGHT - LEFT) // n
                if dots or len(cuts) > 4096:
                    img[y, LEFT + column] = color
                else:
                    edges = np.union1d(
                        np.r_[0, np.flatnonzero(np.diff(column)) + 1], cuts
                    ).astype(int)
                    low, high = (
                        np.minimum.reduceat(y, edges),
                        np.maximum.reduceat(y, edges),
                    )
                    for i, (a, b) in zip(column[edges], zip(low, high)):
                        cv2.line(img, (LEFT + i, a), (LEFT + i, b), color)
            else:
                x = np.linspace(LEFT, RIGHT, n, dtype='i4')
                lines(img, np.column_stack((x, y)), color, cuts, dots)
        if evidence:
            # 橙条对应生成截图的半开样点范围，游标读原值，不能从像素反推。
            lo, hi = evidence['geometry']
            left = max(0, lo-first)
            right = min(n, hi-first)
            if left < right:
                cv2.line(img, (LEFT+left*(RIGHT-LEFT)//n, TOP-3),
                         (LEFT+right*(RIGHT-LEFT)//n, TOP-3), (65, 166, 255), 3)
            x = LEFT+evidence['cursor']*(RIGHT-LEFT)//max(1, n-1)
            cv2.line(img, (x, TOP), (x, BOTTOM), (220, 220, 220))
        for k in range(6):
            seconds = (evidence['times'][round((n-1)*k/5)] if evidence else
                       (req.start + (n - 1) * k / 5) / rate)
            label(
                img,
                f'{seconds:.7g}s',
                (LEFT - (48 if k == 5 else 20) + int((RIGHT - LEFT) * k / 5), 500),
            )
    else:
        x, y = channels.index(req.x), channels.index(req.y)
        if x == y or req.ttl in (req.x, req.y):
            raise ValueError('通道不能重复')
        valid = data[:, channels.index(req.ttl)] < 0.2 if req.ttl else np.ones(n, bool)
        if valid.any():
            idx = np.flatnonzero(valid)
            vx, vy = data[idx, x], data[idx, y]
            x0, x1 = scale(vx)
            y0, y1 = scale(vy)
            pixels = (
                np.column_stack(
                    (
                        LEFT + (RIGHT - LEFT) * (vx - x0) / (x1 - x0),
                        TOP + (BOTTOM - TOP) * (y1 - vy) / (y1 - y0),
                    )
                )
                .round()
                .astype('i4')
            )
            bounds = np.searchsorted(idx, cuts)
            breaks = np.union1d(
                bounds[(bounds > 0) & (bounds < len(idx))],
                np.flatnonzero(np.diff(idx) > 1) + 1,
            ).astype(int)
            if req.mode == 'xy':
                lines(img, pixels, (179, 248, 74), breaks, dots)
            else:
                # 余辉仅来自当前区间内的有序轨迹，回退到相同区间得到相同结果。
                glow = np.zeros(img.shape[:2], np.float32)
                mask = np.empty_like(glow, dtype=np.uint8)
                for group in np.array_split(
                    np.arange(len(pixels)), min(16, len(pixels))
                ):
                    a, b = group[0], group[-1] + 1
                    if a and a not in breaks:
                        a -= 1
                    mask.fill(0)
                    lines(
                        mask,
                        pixels[a:b],
                        255,
                        breaks[(breaks > a) & (breaks < b)] - a,
                        dots,
                    )
                    glow *= 0.88
                    glow += mask
                glow += cv2.GaussianBlur(glow, (9, 9), 2) * 0.65
                intensity = np.log1p(glow * 0.04)
                intensity /= max(1.0, float(intensity.max()))
                img = cv2.add(
                    img, (intensity[:, :, None] * [145, 245, 76]).astype('u1')
                )
            label(img, f'{x0:.5g}', (LEFT, 500))
            label(img, f'{x1:.5g}', (RIGHT - 55, 500))
            label(img, f'{y1:.4g}', (5, TOP + 12))
            label(img, f'{y0:.4g}', (5, BOTTOM))
        else:
            label(img, 'No visible samples in gate', (443, 255))
    unit = evidence['unit'] if evidence else ('a.u.' if demo else 'V')
    label(img, unit, (7, 19))
    ok, buf = cv2.imencode('.png', img, [cv2.IMWRITE_PNG_COMPRESSION, 2])
    if not ok:
        raise ValueError('生成示波画面失败')
    return {
        'png': base64.b64encode(buf).decode('ascii'),
        'start': req.start,
        'count': n,
        'first': first,
        'breaks': len(cuts),
        'triggers': len(triggers) if triggers is not None else None,
    }
