"""主画面标定框的纵向边界，单位为 BEAM 电压。只依赖显示窗，不参与判定。"""
from collections import deque

import numpy as np

from .crown_band import MAX_CROWN_HALF, crown_band, shoulder_bounds


def _follow(previous, target, height):
    delta = target - previous
    if abs(delta) <= .01 * height:
        return previous
    if abs(delta) >= .06 * height:
        return target
    return previous + .5 * delta


class DisplayTracker:
    def __init__(self):
        self.blocks = deque()
        self.last = None

    def add(self, stop, x, y, valid, extent):
        # 峰值在抽稀前取得。基线只需保留少量成对的门控点，不引用大文件或采集缓冲区。
        idx = np.flatnonzero(valid)
        if len(idx) > 1024:
            idx = idx[np.linspace(0, len(idx) - 1, 1024, dtype=np.intp)]
        # 单个高码仍留在简易框视野内，详细顶框扩展需要连续有效点支持。
        z = np.where(valid, y, -np.inf)
        supported = np.minimum(np.minimum(z[:-2], z[1:-1]), z[2:]).max(initial=-np.inf)
        self.blocks.append((stop, extent[3], x[idx], y[idx], extent[2], float(supported)))

    def expire(self, begin):
        while self.blocks and self.blocks[0][0] <= begin:
            self.blocks.popleft()

    def attach(self, display, *, preview_only=False):
        # 后台归档预览不得消费前台窗口或推进平滑器。
        blocks = [b for b in self.blocks if b[0] > display['begin']]
        if not blocks:
            return
        edges = self._measure(blocks)
        if edges is not None:
            display['tracking'] = edges
            if not preview_only:
                self.last = edges

    def _measure(self, blocks):
        if sum(len(b[2]) for b in blocks) < 64:
            return self.last
        x = np.concatenate([b[2] for b in blocks])
        y = np.concatenate([b[3] for b in blocks])
        # 只在扫描两端估计基线，避免中间的低矮内弧把框抬高。
        left, right = np.percentile(x, (3, 97))
        if left >= right:
            return self.last
        ends = y[(x <= left) | (x >= right)]
        low, center, high = map(float, np.percentile(ends, (5, 50, 95)))
        # 换片只剩基线、或当前只有局部噪声时，保持上次有效框。
        plateau = float(np.percentile(y, 95))
        if plateau - center <= 1.5 * (high - low):
            return self.last
        peak = max(b[1] for b in blocks)
        height = peak - center
        top = peak + .035 * height
        bottom = center + min(.12 * height, max(.03 * height, high - center + .01 * height))
        baseline = center - min(.12 * height, max(.02 * height, center - low + .01 * height))
        if self.last:
            # 小幅抖动限速，但同一帧必须包住最高点，并让基线留在两框之间。
            top = max(peak + .02 * height, _follow(self.last['top'], top, height))
            bottom = max(min(bottom, high + .005 * height), _follow(self.last['bottom'], bottom, height))
            baseline = min(center - .015 * height, _follow(self.last['baseline'], baseline, height))
        # 下框贴在基线噪声带下方。限制单个负尖峰能拉动下框的距离。
        floor = min(b[4] for b in blocks)
        baseline = min(baseline, max(center - .22 * height, floor - .015 * height))
        edges = dict(top=top, bottom=bottom, baseline=baseline, baseline_bottom=baseline - .065 * height)
        supported = max(b[5] for b in blocks)
        band = crown_band(x, y, left, right, center, plateau, supported)
        if band:
            mid, half = band
            shoulders = shoulder_bounds(x, y, left, right, center, mid)
            if shoulders:
                lo, hi, lower = shoulders
                half = min(MAX_CROWN_HALF * (mid - center), max(half, mid - lower))
                # 两肩向外移动时立即包住，回缩减速，避免框宽逐帧跳动。
                if self.last and 'crown_left' in self.last:
                    lo = min(lo, .5 * (self.last['crown_left'] + lo))
                    hi = max(hi, .5 * (self.last['crown_right'] + hi))
                edges.update(crown_left=lo, crown_right=hi)
            if self.last and 'crown_center' in self.last:
                # 中线小幅防抖，扩张立即生效，收缩逐帧释放。简易框仍独立追峰。
                stable = _follow(self.last['crown_center'], mid, mid - center)
                half = max(half + abs(stable - mid), .5 * (self.last['crown_half'] + half))
                half = min(half, MAX_CROWN_HALF * (stable - center))
                mid = stable
            if mid - half > bottom:
                edges.update(crown_center=mid, crown_half=half)
        elif self.last and 'crown_center' in self.last:
            mid, half = self.last['crown_center'], self.last['crown_half']
            if mid - half > bottom:
                edges.update(crown_center=mid, crown_half=half)
        if ('crown_center' in edges and 'crown_left' not in edges
                and self.last and 'crown_left' in self.last):
            edges.update(crown_left=self.last['crown_left'], crown_right=self.last['crown_right'])
        return edges
