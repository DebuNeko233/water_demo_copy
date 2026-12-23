"""异常前后各三秒的显示轨迹。会话锁内只保留已有显示块的引用。"""
from collections import deque

import zstandard as zstd

from .recording_bundle import MAX_ARCHIVE

SECONDS = 3
# 仅用于首帧余辉初始化，不扩展用户可拖动的时间轴。
PRE_ROLL = .20
EPS = 1e-6
MAX_FRAMES = 240
MAX_POINTS = 3_500_000


class ReplayBuffer:
    def __init__(self, store):
        self.store = store
        self.frames = deque()
        self.pending = deque()
        self.points = 0
        self.refs = {}

    def _drop(self):
        for batch in self.frames.popleft()['display']['batches']:
            key = id(batch)
            self.refs[key] -= 1
            if not self.refs[key]:
                del self.refs[key]
                self.points -= sum(map(len, batch['paths'])) // 12

    def _flush(self):
        uid, anchor = self.pending.popleft()
        frames = [f for f in self.frames if -SECONDS-PRE_ROLL-EPS <= f['time'] - anchor <= SECONDS+EPS]
        self.store.queue_replay(uid, anchor, frames)

    def reset(self):
        while self.pending:
            self._flush()
        self.frames.clear()
        self.refs.clear()
        self.points = 0

    def due(self, t):
        # 给 30 Hz 到达间隔留出约 3 ms 抖动，避免轻微提前导致隔帧丢弃。
        return not self.frames or t - self.frames[-1]['time'] >= 1/33 - EPS

    def add(self, t, result, display, layout, uid=None):
        if self.frames and t <= self.frames[-1]['time']:
            self.reset()
        # 相邻异常共享缓存，暂停、快进都按源时间计时。
        while self.pending and t > self.pending[0][1] + SECONDS + EPS:
            self._flush()
        if uid:
            self.pending.append((uid, t))
        start = (self.pending[0][1] if self.pending else t) - SECONDS - PRE_ROLL - EPS
        while self.frames and self.frames[0]['time'] < start:
            self._drop()
        for batch in display['batches']:
            key = id(batch)
            if key not in self.refs:
                self.points += sum(map(len, batch['paths'])) // 12
            self.refs[key] = self.refs.get(key, 0) + 1
        self.frames.append(dict(time=t, trigger=bool(uid), frame=result['frame_index'], ng=result['status'] == 'NG',
                                layout=result.get('active_layout') or layout, regions=result['bad_regions'],
                                baseline_bad=result.get('baseline_bad'), display=display))
        while self.pending and t >= self.pending[0][1] + SECONDS - EPS:
            self._flush()
        # 高频硬件超出预算时缩短片段，绝不丢掉已触发事件的零点。
        while len(self.frames) > MAX_FRAMES or self.points > MAX_POINTS:
            if self.pending and self.frames[0]['time'] >= self.pending[0][1]:
                self._flush()
            self._drop()


def pack_replay(anchor, frames, encode):
    batches, lookup, timeline = [], {}, []
    for frame in frames:
        header = frame['display'].copy()
        indices = []
        for batch in header.pop('batches'):
            key = id(batch)
            if key not in lookup:
                lookup[key] = len(batches)
                batches.append(batch)
            indices.append(lookup[key])
        timeline.append(dict(frame, time=round(frame['time'] - anchor, 8), display=header, indices=indices))
    first = next(i for i, frame in enumerate(timeline) if frame['time'] >= -SECONDS-EPS)
    data = encode(dict(frames=timeline[first:], warmup=timeline[:first], batches=batches)).encode()
    if len(data) > MAX_ARCHIVE:
        raise ValueError('回放超出大小上限')
    return zstd.ZstdCompressor(level=3, threads=0, write_checksum=True).compress(data)


def unpack_replay(data):
    try:
        if not data or not 0 < zstd.frame_content_size(data) <= MAX_ARCHIVE:
            raise LookupError
        return zstd.ZstdDecompressor(max_window_size=MAX_ARCHIVE).decompress(
            data, max_output_size=MAX_ARCHIVE, allow_extra_data=False)
    except zstd.ZstdError:
        raise LookupError from None
