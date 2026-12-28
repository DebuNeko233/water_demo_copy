"""异常前后各三秒的显示轨迹。会话锁内只保留已有显示块的引用。"""
from collections import deque
from dataclasses import dataclass, field

import zstandard as zstd

from .recording_bundle import MAX_ARCHIVE
from .wave_alarm import describe

SECONDS = 3
# 仅用于首帧余辉初始化，不扩展用户可拖动的时间轴。
PRE_ROLL = .20
EPS = 1e-6
MAX_FRAMES = 240
MAX_POINTS = 3_500_000


@dataclass(eq=False)
class DisplayBatch:
    # 同一显示块只在当前会话的相邻窗口间复用，不用时间戳猜测两个样点是否相同。
    data: dict
    users: int = 0
    # 仅由归档线程在回放写锁内访问。切换数据目录后各目录独立可读。
    stored: dict = field(default_factory=dict)


class ReplayBuffer:
    def __init__(self, store):
        self.store = store
        self.frames = deque()
        self.pending = deque()
        self.points = 0
        self.refs = {}

    def _drop(self):
        for batch in self.frames.popleft()['display']['batches']:
            batch.users -= 1
            if not batch.users:
                del self.refs[id(batch.data)]
                self.points -= sum(map(len, batch.data['paths'])) // 12

    def _flush(self, count=1):
        jobs = []
        for _ in range(count):
            uid, anchor = self.pending.popleft()
            frames = [f for f in self.frames if -SECONDS-PRE_ROLL-EPS <= f['time'] - anchor <= SECONDS+EPS]
            jobs.append((uid, anchor, frames))
        self.store.queue_replays(jobs)

    def reset(self):
        # 文件结尾或停检时，多条相邻事件同时收尾，只占一个后台队列位置。
        if self.pending:
            self._flush(len(self.pending))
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
        batches = []
        for batch in display['batches']:
            key = id(batch)
            if key not in self.refs:
                self.points += sum(map(len, batch['paths'])) // 12
                self.refs[key] = DisplayBatch(batch)
            ref = self.refs[key]
            ref.users += 1
            batches.append(ref)
        display = dict(display, batches=batches)
        ng = result['status'] == 'NG'
        regions, baseline = result['bad_regions'], result.get('baseline_bad')
        if ng and ((result.get('raw_check') or {}).get('mode') == 'decide' or result.get('bad_pairs')):
            regions = describe(result)[1]
            baseline = 7 in regions
        self.frames.append(dict(time=t, trigger=bool(uid), frame=result['frame_index'], ng=ng,
                                layout=result.get('active_layout') or layout, regions=regions,
                                baseline_bad=baseline, display=display))
        while self.pending and t >= self.pending[0][1] + SECONDS - EPS:
            self._flush()
        # 高频硬件超出预算时缩短片段，绝不丢掉已触发事件的零点。
        while len(self.frames) > MAX_FRAMES or self.points > MAX_POINTS:
            if self.pending and self.frames[0]['time'] >= self.pending[0][1]:
                self._flush()
            self._drop()


def split_replay(anchor, frames):
    batches, lookup, timeline = [], {}, []
    for frame in frames:
        header = frame['display'].copy()
        indices = []
        for batch in header.pop('batches'):
            if batch not in lookup:
                lookup[batch] = len(batches)
                batches.append(batch)
            indices.append(lookup[batch])
        timeline.append(dict(frame, time=round(frame['time'] - anchor, 8), display=header, indices=indices))
    first = next(i for i, frame in enumerate(timeline) if frame['time'] >= -SECONDS-EPS)
    return dict(frames=timeline[first:], warmup=timeline[:first]), batches


def compress(data):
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
