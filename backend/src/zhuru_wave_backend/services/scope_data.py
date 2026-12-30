"""仅供显示的电压序列。过滤和限流在分析之后，不写回原始采样。"""
from base64 import b64encode
from collections import deque

import numpy as np

from .display_sampling import edge_samples, legacy_stride
from .display_tracking import DisplayTracker

MAX_POINTS = 48_000


def encode(x, y, visible, cuts=(), *, join=False, budget=MAX_POINTS):
    """按采样顺序传输可见电压。首个标记指示是否连接上一个显示块的末点。"""
    return _path(x, y, _select(np.flatnonzero(visible), budget), cuts, join)


def _select(indices, budget):
    if len(indices) > budget:
        return indices[np.linspace(0, len(indices)-1, budget, dtype=np.intp)]
    return indices


def _path(x, y, indices, cuts, join):
    if not len(indices):
        return ''
    xy = np.column_stack((x[indices], y[indices])).astype('<f4', copy=False)
    links = np.ones(len(indices), 'u1')
    links[0] = join
    # 消隐只过滤样点。真实缺口即使落在被过滤或抽稀的区间中也要断开。
    if len(cuts):
        edges = np.searchsorted(indices, cuts)
        links[edges[edges < len(indices)]] = 0
    return b64encode(xy.tobytes() + links.tobytes()).decode('ascii')


def timed_path(x, y, visible, rate, *, start=0, previous=None, triggers=None,
               cuts=(), join=False, budget=MAX_POINTS, positions=None, bounds=None, stride=0, thinned=None, seams=None, hardware=False):
    """步长 0 标记不可跨越的边界。保留短缺口的真实时间供渲染器复核。"""
    valid = np.flatnonzero(visible)
    idx = (edge_samples(valid, budget, x, y, bounds)
           if bounds is not None and len(valid) > budget else _select(valid, budget))
    path = _path(x, y, idx, cuts, join)
    if not path:
        return '', '', previous
    # 抽稀后的一步可能包含多个实测点，不能将其当作丢点。只对未抽稀路径放宽短缺口。
    reduced = len(idx) < len(valid)
    if thinned is not None:
        thinned.append(reduced)
    limit = max(1 if reduced else 6, rate * 12e-6)
    pos = idx + start if positions is None else positions[idx]
    delta = np.diff(pos, prepend=previous if previous is not None else pos[0])
    if (not join and not hardware) or delta[0] > limit:
        delta[0] = 0
    if positions is not None or idx is valid:
        delta[delta > limit] = 0
    else:
        breaks = valid[1:][np.diff(valid) > limit]
        delta[np.searchsorted(idx, breaks[breaks <= idx[-1]])] = 0
    # 触发交界只允许作为显示层的候选，步长仍为 0。明确丢块、长时间消隐均不参与。
    boundaries = np.empty(0, dtype=np.intp)
    if stride:
        group = pos // stride
        boundaries = np.flatnonzero(np.diff(group, prepend=group[0] if previous is None else previous // stride))
    elif triggers is not None and len(triggers):
        starts = triggers[:, 0].astype(np.int64)
        starts = starts[(starts > (previous if previous is not None else -1)) & (starts <= pos[-1])]
        boundaries = np.searchsorted(pos, starts)
    elif hardware and previous is not None:
        boundaries = np.array([0])
    if seams is not None:
        eligible = boundaries[(delta[boundaries] > 0) & (delta[boundaries] <= limit)]
        if len(cuts):
            eligible = np.setdiff1d(eligible, np.searchsorted(idx, cuts))
        seams.append(eligible.tolist())
    delta[boundaries] = 0
    if not join:
        delta[0] = 0
    delta[(delta < 0) | (delta > 65535)] = 0
    return path, b64encode(delta.astype('<u2').tobytes()).decode('ascii'), int(pos[-1])


def _extent(x, y, valid):
    """抽稀前保留完整范围，含稀疏批次。稳健极值仅用于识别有效波形。"""
    n = int(valid.sum())
    if not n:
        return []
    trim = max(1, n // 500) if n >= 8 else 0
    full, stable = [], []
    for axis in (x, y):
        values = axis[valid]
        full.extend((float(values.min()), float(values.max())))
        values.partition((trim, n-1-trim))
        stable.extend((float(values[trim]), float(values[-1-trim])))
    return full + stable + [n]


def _bounds(source):
    return [source.scan_min, source.scan_max, source.beam_min, source.beam_max]


def packet(source, batches, *, reset, begin, end, rate, live=False):
    return dict(format='xy-f32le-link-v1', batches=batches, reset=reset, sample_rate=rate,
                begin=begin, end=end, bounds=_bounds(source), trail_span=.150 * (1 if live else rate))


def snapshot_data(cap):
    points = cap.pipeline.points
    if points.received:
        # 硬件单个触发可能只有半条边，静态标定画面与定位共用同一组门控样点。
        batches = []
        previous = None
        for indices, x, y in points.blocks:
            seams = []
            path, steps, previous = timed_path(x, y, np.ones(len(x), bool), cap.pipeline.rate,
                                        positions=indices, previous=previous, hardware=True, seams=seams)
            batches.append(dict(start=int(indices[0]), stop=int(indices[-1])+1, paths=[path], steps=[steps], seams=seams))
        return packet(cap.source, batches, reset=True, rate=cap.pipeline.rate, begin=batches[0]['start'], end=batches[-1]['stop'])
    # 标定使用形态窗。异常记录从主画面取当前显示窗。
    return DisplayWindow().offline(cap, analysis=True)


class DisplayWindow:
    """离线按样点更新，实时按收到时间保留。慢客户端仅丢显示增量。"""

    def __init__(self, *, track=False):
        self.tracker = DisplayTracker() if track else None
        # 只引用已经编码的显示块。保留滚动窗内的旧增量，避免事件时再次抽稀。
        self.visible = deque()
        self.visible_points = 0
        self.protect_pending = False
        self.last = None
        self.last_point = None
        self.pending = deque(maxlen=64)
        self.reset = True
        self.join = False
        self.gaps = np.empty(0, dtype=np.int64)
        self.stride = 0

    def enable_tracking(self):
        if self.tracker is None:
            self.tracker = DisplayTracker()

    def _retain(self, batches, begin, reset):
        if reset:
            self.visible.clear()
            self.visible_points = 0
        for batch in batches:
            # 每点两个 f32 和一个链接字节，Base64 后正好 12 字节。
            size = sum(map(len, batch['paths'])) // 12
            if size:
                self.visible.append((batch, size))
                self.visible_points += size
        while self.visible and (self.visible[0][0]['stop'] <= begin or self.visible_points > 1_000_000):
            _, count = self.visible.popleft()
            self.visible_points -= count
        if self.tracker:
            self.tracker.expire(begin)

    def keyframe(self, display, view):
        # 完整帧同时供主画布和归档使用。保留原投影供七区坐标变换。
        return dict(display, reset=True, batches=[batch for batch, _ in self.visible if batch['stop'] > display['begin']],
                    capture=dict(view=view, restart=display['reset']))

    def observe_result(self, result):
        # 一个显示包可能合并多帧、多个已完成的检测窗。观察模式命中也要保留交叉证据。
        raw = result.get('raw_check') or {}
        self.protect_pending |= result.get('status') == 'NG' or any(
            row.get('status') == 'NG' or any(
                row.get('checks', {}).get(key, {}).get('hit') is True
                for key in ('inner_cross', 'central_cross')
            )
            for row in (raw, *raw.get('windows', ()))
        )

    def _publish(self, display):
        if self.protect_pending:
            display['protect_crossings'] = True
            self.protect_pending = False
        return display

    def _section(self, pipe, lo, hi, budget, bounds, analysis):
        ranges = []
        paths, steps, thinned, seams = [], [], [], []
        for block in pipe.blocks(lo, hi):
            x, y, valid = pipe.gated(block)
            visible = pipe._visible(x, y, valid) if analysis else valid
            if not analysis and (extent := _extent(x, y, valid)):
                ranges.append(extent)
                if self.tracker:
                    self.tracker.add(hi, x, y, valid, extent)
            # 文件分段保持连续。采集断点和独立触发边界分别由链接和步长标记。
            cuts = ()
            if self.gaps.size:
                a, b = self.gaps.searchsorted([block.start, block.start+len(x)])
                cuts = self.gaps[a:b] - block.start
            path, timing, self.last_point = timed_path(
                x, y, visible, pipe.rate, start=block.start, previous=self.last_point,
                triggers=block.triggers, cuts=cuts, join=self.join, stride=self.stride, bounds=bounds, thinned=thinned,
                seams=seams, budget=max(1, round(budget*len(x)/(hi-lo))))
            if path:
                paths.append(path)
                steps.append(timing)
                self.join = True
            if len(cuts) and not visible[cuts[-1]:].any():
                self.join = False
        return paths, steps, thinned, seams, ranges

    def offline(self, cap, *, analysis=False):
        pipe = cap.pipeline
        if cap.source.kind == 'csv' and not analysis:
            # advance 后 index 指向下一帧。形态窗在尾部可能已冻结，不能用它推算播放位置。
            # 窗口短于一帧时，最后一帧仍需显示到选区末点。
            t = pipe.duration if cap.index == pipe.count else (cap.index - 1) / pipe.fps
            lo, hi = pipe.sample_span(t, cap.source.import_window_ms / 1000)
        else:
            lo, hi = pipe.previous.geometry
        seconds = cap.source.import_window_ms / 1000 if cap.source.kind == 'csv' else cap.source.raw_window_s
        return self.recorded(pipe, cap.source, lo, hi, seconds * pipe.rate, analysis=analysis)

    def recorded(self, pipe, source, lo, hi, span, *, analysis=False):
        """导入检测与独立回放共用的样点窗口，显示层不推进检测器。"""
        reset = self.last is None or not lo <= self.last <= hi
        if reset:
            if self.tracker:
                self.tracker = DisplayTracker()
            self.last_point = None
            self.join = False
            self.stride = legacy_stride(pipe.recording) if pipe.recording is not None else 0
            gaps = getattr(pipe.recording, 'break_offsets', ())
            self.gaps = np.asarray(gaps, dtype=np.int64)
        start = lo if reset else self.last
        batches = []
        # 首次/跳转时拆成短段，后续可按时间移除过期的余辉。
        step = max(1, round(pipe.rate/30))
        for a in range(start, hi, step):
            b = min(a+step, hi)
            limit = max(1, round(MAX_POINTS*(b-a)/(hi-start)))
            paths, steps, thinned, seams, ranges = self._section(
                pipe, a, b, min(limit, 12000), _bounds(source), analysis)
            batches.append(dict(start=a, stop=b, paths=paths, steps=steps, thinned=thinned, seams=seams))
            if not analysis:
                batches[-1]['ranges'] = ranges
        self.last = hi
        result = packet(source, batches, reset=reset, begin=lo, end=hi, rate=pipe.rate)
        if not analysis:
            result['viewport'] = dict(auto=False, span=span)
            self._retain(batches, lo, reset)
            if self.tracker:
                self.tracker.attach(result)
        return self._publish(result)

    def ingest(self, cap):
        chunk = cap.previous
        if chunk is None or cap.quality == 'ACQUISITION_GAP':
            self._retain((), 0, True)
        if (chunk is None or cap.quality == 'ACQUISITION_GAP'
                or len(self.pending) == self.pending.maxlen):
            if self.tracker:
                self.tracker = DisplayTracker()
            self.pending.clear()
            self.protect_pending = False
            self.last_point = None
            self.join = False
            self.reset = True
        if chunk is None:
            return
        pipe = cap.pipeline
        x, y = (chunk.samples[:, col] for col in pipe.columns)
        valid = (chunk.samples[:, pipe.ttl] < .2 if pipe.ttl is not None
                 else np.ones(len(x), dtype=bool))
        hardware = cap.source.kind == 'hantek'
        thinned, seams = [], []
        path, steps, self.last_point = timed_path(
            x, y, valid, pipe.rate,
            start=chunk.start, previous=self.last_point, hardware=hardware, seams=seams,
            join=self.join and not hardware, budget=cap.source.device_block_size if hardware else 4096,
            bounds=_bounds(cap.source), thinned=thinned)
        if not path:
            return
        self.join = True
        extent = _extent(x, y, valid)
        if self.tracker and extent:
            self.tracker.add(chunk.received, x, y, valid, extent)
        batch = dict(start=chunk.received, stop=chunk.received, paths=[path], steps=[steps],
                     thinned=thinned, seams=seams, ranges=[extent] if extent else [])
        self.pending.append(batch)
        # 后台判定不依赖客户端的拉帧速度。
        span = cap.source.capture_window_ms / 1000 if hardware else cap.source.raw_window_s
        self._retain((batch,), chunk.received - span, False)

    def live(self, cap, now, *, preview_only=False):
        # 使用接收时间裁剪显示批次，不改变触发、检测或录制数据。
        source = cap.source
        span = source.capture_window_ms / 1000 if source.kind == 'hantek' else source.raw_window_s
        lo = now - span
        items = [] if preview_only else [b for b in self.pending if b['stop'] >= lo]
        result = packet(cap.source, items, reset=self.reset, begin=lo, end=now,
                        rate=getattr(cap.pipeline, 'rate', 0), live=True)
        result['viewport'] = dict(auto=False, span=span)
        if self.tracker:
            self.tracker.attach(result, preview_only=preview_only)
        if preview_only:
            # 后台回放缓存不消费下一次界面拉帧的增量或交叉保护标志。
            if self.protect_pending:
                result['protect_crossings'] = True
            return result
        self._retain((), lo, False)
        self.pending.clear()
        self.reset = False
        return self._publish(result)
