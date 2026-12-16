"""录制复核与异常复核共用的数值视图。相邻可见样点按采样顺序连线。"""
from base64 import b64encode

import numpy as np

from .collector_csv import CHANNELS
from .scope_data import encode


def scale(values):
    low, high = float(values.min()), float(values.max())
    margin = (high - low) * .06 if high > low else max(.01, abs(low) * .1)
    return low-margin, high+margin


def render(window, req, *, evidence=None, bounds=None):
    samples, channels, rate, triggers, first, cuts, demo = window
    n = len(samples)
    info = dict(mode=req.mode, unit=evidence['unit'] if evidence else ('a.u.' if demo else 'V'))
    if req.mode in ('split', 'overlay'):
        cols = [channels.index(ch) for ch in req.channels]
        if not cols or len(set(cols)) != len(cols):
            raise ValueError('请勾选不同通道')
        # 保留全量 float32 窗口；前端按实际像素宽度分通道求极值。
        data = np.ascontiguousarray(samples[:, cols], dtype='<f4')
        info.update(format='time-f32le-v1', count=n, values=b64encode(data).decode('ascii'),
                    cuts=[int(i) for i in cuts],
                    labels=[('SCAN', 'BEAM')[i] if evidence else 'CH'+str(CHANNELS.index(channels[i])+1)
                            for i in cols],
                    ranges=[scale(data[:, i] if req.mode=='split' else data) for i in range(len(cols))],
                    times=[req.start/rate, (req.start+n-1)/rate])
        if evidence:
            lo, hi = evidence['geometry']
            info.update(cursor=evidence['cursor'], geometry=[lo-first, hi-first],
                        times=[float(evidence['times'][0]), float(evidence['times'][-1])])
    else:
        x, y = channels.index(req.x), channels.index(req.y)
        if x == y or req.ttl in (req.x, req.y):
            raise ValueError('通道不能重复')
        valid = samples[:, channels.index(req.ttl)] < .2 if req.ttl else np.ones(n, bool)
        vx, vy = samples[:, x], samples[:, y]
        if bounds is None:
            bounds = [*scale(vx[valid]), *scale(vy[valid])] if valid.any() else [-1,1,-1,1]
        else:
            left, right, low, high = bounds
            valid &= (vx >= left) & (vx <= right) & (vy >= low) & (vy <= high)
        path = encode(vx, vy, valid, cuts, budget=n)
        info.update(format='xy-f32le-link-v1', bounds=bounds, reset=True, begin=0, end=n,
                    batches=[dict(start=0, stop=n, paths=[path])])
    return dict(display=info, start=req.start, count=n, first=first, breaks=len(cuts),
                triggers=len(triggers) if triggers is not None else None)
