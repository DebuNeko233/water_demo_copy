"""会话时间轴用采样序号，主机完成时刻只用于回溯，不能证明触发间连续。"""
from bisect import bisect_right
from dataclasses import dataclass
import shutil

import numpy as np

from .collector_recording import (BLOCK_FRAMES, CollectorRecording, copy_recording,
                                  frame_range, read_header)
from .recording_metadata import _json, session_headers, capture_index


@dataclass(frozen=True)
class SampleBlock:
    start: int
    samples: np.ndarray
    channels: tuple
    # 每行依次为全局起点、窗口长度、主机完成毫秒。首尾窗口可跨文件。
    triggers: np.ndarray | None


class RecordingSession:
    def __init__(self, cache, source, *, manifest=None, external=False):
        # 回放可直接只读原始清单目录，生产配置继续使用独立缓存。
        whole = manifest is not None
        if whole:
            self.root = manifest.parent
        elif external:
            # 单独打开原始分段时，使用同目录中已经过 inspect_recording 核对的清单。
            self.root = cache.parent
        else:
            self.root = cache.with_suffix('.session')
        self.index = self.single = None
        self.metadata = {}
        # 单通道只允许在外部时域回放中读取，不可作为检测来源。
        self.external = external
        self.physical_only = source is None and external
        self.roles = () if self.physical_only else (source.scan_channel, source.beam_channel, source.ttlb_channel)
        manifest = self.root/'metadata.json'
        if manifest.exists():
            self.metadata = _json(manifest)
        gaps = self.metadata.get('break_offsets', [])
        if not isinstance(gaps, list) or not all(type(n) is int and 0 <= n < 2**63 for n in gaps):
            raise ValueError('录制断点无效')
        self.break_offsets = sorted(gaps)
        if not whole and cache.is_file():
            self.parts = [(cache, read_header(cache))]
            self.frames = self.parts[0][1].frames
        else:
            self.parts, self.frames = session_headers(manifest, self.metadata)
        header = self.parts[0][1]
        self.channels = tuple(header.channels)
        self.starts = [h.start for _, h in self.parts]
        self.rate, self.start_index = header.rate, header.start
        try:
            first = CollectorRecording(self.parts[0][0], *self.roles, session=True, physical_only=self.physical_only)
            self.columns, self.ttlb_column = first.columns, first.ttlb_column
            if len(self.parts) == 1:
                self.single = first
            else:
                first.close()
            total = self.metadata.get('total_frames', self.frames)
            if not external or self.metadata:
                self.index = capture_index(self.root/'capture_index.bin', total)
            if self.index is not None and self.start_index + self.frames > total:
                raise ValueError('选中分段超出采集窗口索引')
        except Exception:
            self.close()
            raise

    @property
    def values(self):
        return self.single.values if self.single else None

    def frame_range(self, start_s=0., duration_s=0.):
        return frame_range(self.frames, self.rate, start_s, duration_s)

    def triggers(self, start, end):
        if self.index is None or start >= end:
            return None
        starts = self.index[:, 0]
        i = int(starts.searchsorted(np.uint64(start), 'right')) - 1
        j = int(starts.searchsorted(np.uint64(end)))
        return np.array(self.index[i:j])

    def blocks(self, lo, hi):
        if not 0 <= lo <= hi <= self.frames:
            raise ValueError('超出录制范围')
        pos, stop = self.start_index + lo, self.start_index + hi
        while pos < stop:
            path, h = self.parts[bisect_right(self.starts, pos)-1]
            part = self.single or CollectorRecording(path, *self.roles, session=True, physical_only=self.physical_only)
            try:
                if part.header != h:
                    raise ValueError('录制分段已变化，请重新导入')
                while pos < min(stop, h.start+h.frames):
                    end = min(pos+BLOCK_FRAMES, stop, h.start+h.frames)
                    # 返回有所有权的副本，跨分段或关闭映射后仍能安全使用。
                    samples = np.array(part.values[pos-h.start:end-h.start])
                    if self.external and not np.isfinite(samples).all():
                        raise ValueError('采样数据含无效值')
                    yield SampleBlock(pos, samples, self.channels, self.triggers(pos, end))
                    pos = end
            finally:
                if self.single is None:
                    part.close()

    def close(self):
        if self.single is not None:
            self.single.close()
        if self.index is not None:
            self.index._mmap.close()
            self.index = None


def discard_recording(cache):
    cache.unlink(missing_ok=True)
    shutil.rmtree(cache.with_suffix('.session'), ignore_errors=True)


def save_recording(path, cache, source, *, whole, manual, manifest_selected):
    """缓存只在配置提交后可见。完整会话按原分段保存，单段兼容旧布局。"""
    root = cache.with_suffix('.session')
    manifest = path.with_name('metadata.json')
    if manifest_selected or (manifest.is_file() and not manual):
        metadata = _json(manifest)
        root.mkdir()
        shutil.copyfile(manifest, root/'metadata.json')
        display = path.with_name('crt_display_settings.json')
        if display.exists():
            try:
                _json(display)
            except ValueError:
                if not manual:
                    raise
            else:
                shutil.copyfile(display, root/display.name)
        ix = path.with_name('capture_index.bin')
        if ix.exists() or ix.is_symlink():
            total = metadata.get('total_frames')
            validated = capture_index(ix, total)
            if validated is None:
                raise ValueError('录制索引已移除')
            validated._mmap.close()
            shutil.copyfile(ix, root/ix.name)
    if whole:
        parts, _ = session_headers(manifest, metadata)
        for file, header in parts:
            dest = root/file.name
            shutil.copyfile(file, dest)
            part = CollectorRecording(dest, source.scan_channel, source.beam_channel,
                                      source.ttlb_channel, session=True)
            try:
                if part.header != header:
                    raise ValueError('导入过程中录制文件发生变化')
                part.validate_values()
            finally:
                part.close()
    else:
        copy_recording(path, cache, source.scan_channel, source.beam_channel,
                       source.recording_start_s, source.recording_duration_s, source.ttlb_channel)
    rec = RecordingSession(cache, source)
    try:
        rec.frame_range(source.recording_start_s, source.recording_duration_s)
    finally:
        rec.close()
