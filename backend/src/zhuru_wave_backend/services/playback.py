"""独立只读回放。按半开样点区间读取，不修改设备来源、检测器或生产标定。"""

import math
import os
import re
from collections import OrderedDict
from contextlib import closing, contextmanager, ExitStack
from pathlib import Path
from threading import BoundedSemaphore, Lock
from uuid import uuid4

import numpy as np

from .collector_csv import CHANNELS
from .recording_bundle import recording_path
from .recording_metadata import _json, inspect_recording
from .recording_session import RecordingSession
from .display_sampling import legacy_stride
from .recording_writer import check_space
from .wave_storage import output_folder
from .video_source import VideoSourceSettings
from .scope_data import DisplayWindow
from .waveform_pipeline import WaveformPipeline


def _display_bounds(meta, info):
    """沿用录制时的坐标，只对已知物理映射生效。旧文件可缺少显示配置。"""
    if not info['mapping']:
        return None
    values = meta.get('bounds')
    if not isinstance(values, list):
        values = [info['ranges'].get(k) for k in ('scan_min', 'scan_max', 'beam_min', 'beam_max')]
    if (len(values) == 4 and all(type(v) in (int, float) and -1e6 <= v <= 1e6 for v in values)
            and values[0] < values[1] and values[2] < values[3]):
        return tuple(values)
    return None


class PlaybackLibrary:
    def __init__(self, root, *, storage=None):
        self.storage = storage
        self.root = root
        self.lock = Lock()
        self.slots = BoundedSemaphore(2)
        self.opened = OrderedDict()
        self._monitor = None

    def libraries(self):
        return tuple(self.storage.recordings()) if self.storage else (self.folder(),)

    def folder(self):
        if self.storage:
            return output_folder(self.storage.current, 'recordings')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink():
            raise ValueError('录制目录无效')
        return self.root

    def catalog(self, current):
        entries = []
        seen = set()
        for directory in self.libraries():
            try:
                for item in self._entries(directory, current):
                    if item['id'] not in seen:
                        entries.append(item)
                        seen.add(item['id'])
            except OSError:
                continue
        return sorted(entries, key=lambda r: r['created'], reverse=True)

    def _entries(self, directory, current):
        entries = []
        for folder in directory.iterdir():
            if (
                not re.fullmatch('[0-9a-f]{32}', folder.name)
                or folder.is_symlink()
                or not folder.is_dir()
                or folder.name == current
            ):
                continue
            path = folder / 'metadata.json'
            try:
                meta = _json(path)
                if not math.isfinite(float(meta['actual_rate_hz'])):
                    raise ValueError('Invalid rate')
                entries.append(
                    {
                        'id': folder.name,
                        'created': int(meta['start_unix_ms']),
                        'frames': int(meta['total_frames']),
                        'rate': float(meta['actual_rate_hz']),
                        'source': meta.get('source'),
                        'complete': bool(meta.get('complete')),
                        'readable': True,
                    }
                )
            except (OSError, ValueError, KeyError, TypeError, OverflowError):
                entries.append(
                    {
                        'id': folder.name,
                        'created': int(folder.stat().st_mtime * 1000),
                        'complete': False,
                        'readable': False,
                    }
                )
        return entries

    def close(self):
        with self.lock:
            self._monitor = None
            while self.opened:
                self.opened.popitem()[1][-1].close()

    def open(self, key, selected, *, physical=False):
        with ExitStack() as lifetime:
            path = lifetime.enter_context(recording_path(selected))
            return self._open(key, path, physical, lifetime)

    def _open(self, key, selected, physical, lifetime):
        if physical and (key or not selected or Path(selected).name.lower() != 'metadata.json'):
            raise ValueError('按物理通道回看需要外部录制清单')
        if bool(key) == bool(selected):
            raise ValueError('请选择一个录制')
        if key:
            if not re.fullmatch('[0-9a-f]{32}', key):
                raise ValueError('录制编号无效')
            for root in self.libraries():
                if (root / key).is_dir():
                    path = root / key / 'metadata.json'
                    break
            else:
                raise ValueError('录制不存在或目录不可用')
        else:
            path = Path(selected)
        if not path.is_absolute() or path.is_symlink() or path.parent.is_symlink():
            raise ValueError('录制路径无效')
        # 本机分段不能绕过发布清单，避免未收尾的录制被当作完整外部文件。
        if path.suffix.lower() == '.zwraw' and (
            path.parent.parent.resolve() in self.libraries()
            or (path.parent / 'source_index.bin').exists()
        ):
            if not path.with_name('metadata.json').is_file():
                raise ValueError('本机录制尚未发布清单')
        file, info = inspect_recording(str(path), manual=physical)
        whole = info['part'] == '*'
        if whole and path.suffix.lower() == '.zwraw':
            # 整次回放须监测清单本身的变更，不能只监测最初点击的分段。
            path = path.with_name('metadata.json')
        channels = info['channels']
        mapping = info['mapping'] or {
            'scan_channel': channels[0],
            'beam_channel': channels[1] if len(channels)>1 else '',
            'ttlb_channel': '',
        }
        source = VideoSourceSettings(kind='csv', **mapping) if len(channels)>1 else None
        manifest = path if whole else None
        with closing(RecordingSession(file, source, manifest=manifest, external=True)) as rec:
            demo = rec.metadata.get('source') == 'live_demo'
            if whole and (
                'pre_blocks' in rec.metadata or (rec.root / 'source_index.bin').exists()
            ):
                origin = rec.root / 'source_index.bin'
                if (
                    rec.index is None
                    or rec.metadata.get('blocks') != len(rec.index)
                    or origin.is_symlink()
                    or origin.stat().st_size != 8 + 24 * len(rec.index)
                ):
                    raise ValueError('录制索引不完整')
                with origin.open('rb') as f:
                    if f.read(8) != b'ZVORG01\0':
                        raise ValueError('来源索引无效')
            bounds = _display_bounds(rec.metadata, info)
            seconds = rec.metadata.get('raw_window_s', .5)
            display_ms = rec.metadata.get('display_window_ms')
            if type(display_ms) is not int or not 20 <= display_ms <= 2000:
                display_ms = round(seconds * 1000) if demo and type(seconds) in (float, int) and .02 <= seconds <= 2 else 250
            result = {
                'display_window_ms': display_ms,
                'recorded_scale': bounds is not None,
                'window_s': seconds if type(seconds) in (float, int) and .02 <= seconds <= 2 else .5,
                'handle': uuid4().hex,
                'frames': rec.frames,
                'rate': rec.rate,
                'channels': channels,
                'segments': len(rec.parts),
                'unit': 'a.u.' if demo else 'V',
                'x': mapping['scan_channel'],
                'y': mapping['beam_channel'],
                'ttl': mapping['ttlb_channel'],
                'complete': rec.metadata.get('complete'),
                'indexed': rec.index is not None,
                'independent': not demo,
                'gaps': len(rec.metadata.get('break_offsets', [])),
            }
        with self.lock:
            self.opened[result['handle']] = (
                file,
                source,
                manifest,
                path.stat().st_mtime_ns,
                result['indexed'],
                bounds,
                lifetime.pop_all(),
            )
            while len(self.opened) > 16:
                self.opened.popitem(last=False)[1][-1].close()
        return result

    def display_bounds(self, handle, x, y):
        with self.lock:
            if handle not in self.opened:
                raise ValueError('请重新打开录制')
            _, source, _, _, _, bounds, _ = self.opened[handle]
            if source and (x, y) == (source.scan_channel, source.beam_channel):
                return bounds
            return None

    @contextmanager
    def _recording(self, handle, axes=None):
        # 调用方持锁到内存映射释放，避免同时淘汰临时目录。
        if handle not in self.opened:
            raise ValueError('请重新打开录制')
        file, source, manifest, stamp, indexed, bounds, _ = self.opened[handle]
        if axes:
            x, y, ttl = axes
            if not source:
                raise ValueError('检测画面需要两个通道')
            settings = dict(scan_channel=x, beam_channel=y, ttlb_channel=ttl)
            if bounds and (x, y) == (source.scan_channel, source.beam_channel):
                settings.update(zip(('scan_min', 'scan_max', 'beam_min', 'beam_max'), bounds))
            source = VideoSourceSettings(kind='csv', **settings)
        path = manifest or file
        if (
            path.is_symlink()
            or path.parent.is_symlink()
            or file.is_symlink()
            or path.stat().st_mtime_ns != stamp
        ):
            raise ValueError('录制已改变，请重新打开')
        with closing(RecordingSession(file, source, manifest=manifest, external=True)) as rec:
            if indexed and rec.index is None:
                raise ValueError('触发索引已丢失')
            yield rec, source

    def monitor(self, req):
        axes = (req.x, req.y, req.ttl)
        with self.lock, self._recording(req.handle, axes) as (rec, source):
            if not 0 <= req.start < rec.frames or not 1 <= req.count <= max(1, round(2 * rec.rate)):
                raise ValueError('回放区间无效')
            end = min(req.start + req.count, rec.frames)
            key = (req.handle, axes, req.count)
            # 仅保留最近一个独立回放窗。客户端确认接收上一帧后才能续传增量。
            prior, self._monitor = self._monitor, None
            if prior and prior[0] == (key, req.cursor) and prior[1] < req.start:
                window = prior[2]
            else:
                window = DisplayWindow(track=True)
            pipe = WaveformPipeline(source, rec.frames / rec.rate, recording=rec, hi=rec.frames)
            display = window.recorded(pipe, source, req.start, end, req.count)
            display['unit'] = 'a.u.' if rec.metadata.get('source') == 'live_demo' else 'V'
            cursor = uuid4().hex
            self._monitor = ((key, cursor), req.start, window)
            first, stop = rec.start_index + req.start, rec.start_index + end
            triggers = rec.triggers(first, stop)
            return dict(display=display, cursor=cursor, start=req.start, count=end-req.start,
                        first=first, breaks=sum(first < gap < stop for gap in rec.break_offsets),
                        triggers=len(triggers) if triggers is not None else None)

    def read(self, handle, start, count, *, xy=False):
        with self.lock, self._recording(handle) as (rec, _):
            if not 0 <= start < rec.frames or not 1 <= count <= 1_000_000:
                raise ValueError('回放区间无效')
            end = min(start + count, rec.frames)
            samples = np.empty((end - start, len(rec.channels)), dtype='<f4')
            for block in rec.blocks(start, end):
                pos = block.start - rec.start_index - start
                samples[pos : pos + len(block.samples)] = block.samples
            first = start + rec.start_index
            triggers = rec.triggers(first, end + rec.start_index)
            gaps = rec.metadata.get('break_offsets', [])
            if not isinstance(gaps, list) or not all(type(n) is int for n in gaps):
                raise ValueError('录制断点无效')
            demo = rec.metadata.get('source') == 'live_demo'
            cuts = [n - first for n in gaps if first < n < first + len(samples)]
            # 推断的旧录制边界只作用于 XY 画笔，绝不写入触发索引或导出。
            stride = legacy_stride(rec) if xy and triggers is None else 0
            return (
                samples,
                rec.channels,
                rec.rate,
                triggers,
                first,
                sorted(set(cuts)),
                demo,
            ) + ((stride,) if xy else ())

    def export(self, handle, start, count):
        folder = self.folder() / 'exports'
        data, channels, rate, triggers, first, _, demo = self.read(handle, start, count)
        if len(data) != count:
            raise ValueError('导出终点超过录制范围')
        folder.mkdir(exist_ok=True)
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError('导出目录无效')
        check_space(folder)
        out = folder / f'wave_{start}_{start + count}_{uuid4().hex[:10]}.csv'
        temp = out.with_suffix('.tmp')
        unit = 'au' if demo else 'V'
        try:
            with temp.open('x', encoding='ascii', newline='') as f:
                names = [f'CH{CHANNELS.index(ch) + 1}_{unit}' for ch in channels]
                f.write(
                    'sample_index,time_s,block_start,host_ms,' + ','.join(names) + '\n'
                )
                # 限制临时表大小。9 位有效数字可往返 float32。
                for pos in range(0, len(data), 16384):
                    part = data[pos : pos + 16384]
                    ix = np.arange(first + pos, first + pos + len(part), dtype=np.int64)
                    if triggers is not None:
                        rows = triggers[
                            np.searchsorted(
                                triggers[:, 0], ix.astype('uint64'), side='right'
                            )
                            - 1
                        ]
                        block, host = rows[:, 0], rows[:, 2]
                    else:
                        block = host = np.full(len(ix), -1)
                    table = np.column_stack(
                        (ix, (ix - first + start) / rate, block, host, part)
                    )
                    np.savetxt(
                        f,
                        table,
                        delimiter=',',
                        fmt=['%d', '%.15g', '%d', '%d'] + ['%.9g'] * len(channels),
                    )
                f.flush()
                os.fsync(f.fileno())
            temp.replace(out)
        finally:
            temp.unlink(missing_ok=True)
        return {'name': out.name, 'frames': len(data)}
