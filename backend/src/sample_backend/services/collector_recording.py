"""Wave Collector zwraw-v1：按原生64字节头校验和映射，不推断跨触发窗连续性。"""
from dataclasses import dataclass
import math
import struct
from pathlib import Path

import numpy as np

from .collector_csv import CHANNELS

HEADER = struct.Struct('<8sIIIIdQQQ8s')
MAX_RECORDING_BYTES = 8_000_000_000
BLOCK_FRAMES = 100_000


@dataclass(frozen=True)
class RecordingHeader:
    mask: int
    rate: float
    start: int
    frames: int
    unix_ms: int

    @property
    def channels(self):
        return [name for i, name in enumerate(CHANNELS) if self.mask & (1 << i)]


def read_header(path, *, session=False):
    """预览只读文件头，通道角色要等元数据解析完成后才能确定。"""
    path = Path(path)
    if not path.is_absolute() or path.suffix.lower() != '.zwraw' or not path.is_file():
        raise ValueError('请选择本机的 .zwraw 录制文件')
    try:
        size = path.stat().st_size
        if not HEADER.size <= size <= MAX_RECORDING_BYTES:
            raise ValueError('ZWRAW 文件不完整或超过 8 GB')
        with path.open('rb') as stream:
            header = stream.read(HEADER.size)
        magic, version, mask, count, kind, rate, start, frames, unix_ms, _ = HEADER.unpack(header)
        if (magic != b'ZWRAW01\0' or version != 1 or kind != 1
                or mask < 1 or mask > 15 or count != mask.bit_count()):
            raise ValueError('不支持或损坏的 Wave Collector 录制文件头')
        if not math.isfinite(rate) or rate <= 0 or frames < (1 if session else 100):
            raise ValueError('录制采样率无效或不足 100 帧')
        if not 0 < frames / rate <= 86400:
            raise ValueError('录制时长须大于 0 且不超过 24 小时')
        if size != HEADER.size + frames * count * 4:
            raise ValueError('录制文件未结束或已截断，请先在采集端停止录制')
        return RecordingHeader(mask, rate, start, frames, unix_ms)
    except (OSError, struct.error) as exc:
        raise ValueError('无法读取完整的 Wave Collector 录制文件') from exc


class CollectorRecording:
    def __init__(self, path, scan_channel='X1', beam_channel='Y1', ttlb_channel='', *, session=False, physical_only=False):
        self.path = Path(path)
        self.values = None
        try:
            header = read_header(self.path, session=session)
            self.header = header
            channels = header.channels
            if physical_only and (not session or len(channels)!=1):
                raise ValueError('仅单通道时域回放可省略映射')
            if not physical_only and (scan_channel == beam_channel or scan_channel not in channels or beam_channel not in channels):
                raise ValueError('请选择录制文件中存在的两个不同通道作为 SCAN 和 BEAM')
            if ttlb_channel and (ttlb_channel not in channels or ttlb_channel in (scan_channel, beam_channel)):
                raise ValueError('TTLB 必须是录制中独立于 SCAN、BEAM 的有效通道')
            self.ttlb_column = channels.index(ttlb_channel) if ttlb_channel else None
            self.rate, self.frames, self.start_index = header.rate, header.frames, header.start
            self.columns = [0] if physical_only else [channels.index(scan_channel), channels.index(beam_channel)]
            self.values = np.memmap(self.path, dtype='<f4', mode='r', offset=HEADER.size,
                                    shape=(header.frames, len(channels)))
        except (OSError, struct.error) as exc:
            self.close()
            raise ValueError('无法读取完整的 Wave Collector 录制文件') from exc

    def frame_range(self, start_s=0., duration_s=0.):
        return frame_range(self.frames, self.rate, start_s, duration_s)

    def validate_values(self):
        # 分块检查所有通道，临时内存与录制长度无关。
        for lo in range(0, self.frames, BLOCK_FRAMES):
            if not np.isfinite(self.values[lo:lo + BLOCK_FRAMES]).all():
                raise ValueError('录制数据含 NaN/Inf')

    def close(self):
        if self.values is not None:
            self.values._mmap.close()
            self.values = None


def copy_recording(source, target, scan_channel, beam_channel, start_s=0., duration_s=0.,
                   ttlb_channel=''):
    """先保存完整本地副本再验证；失败不替换原来的数据来源。"""
    source = Path(source)
    if not source.is_absolute() or source.suffix.lower() != '.zwraw' or not source.is_file():
        raise ValueError('请选择本机的 .zwraw 录制文件')
    recording = CollectorRecording(source, scan_channel, beam_channel, ttlb_channel)
    try:
        recording.frame_range(start_s, duration_s)
    finally:
        recording.close()
    try:
        with source.open('rb') as src, Path(target).open('xb') as dst:
            total = 0
            while block := src.read(4 * 1024 * 1024):
                total += len(block)
                if total > MAX_RECORDING_BYTES:
                    raise ValueError('ZWRAW 文件超过 8 GB')
                dst.write(block)
        recording = CollectorRecording(target, scan_channel, beam_channel, ttlb_channel)
        try:
            recording.frame_range(start_s, duration_s)
            recording.validate_values()
        finally:
            recording.close()
    except (OSError, ValueError):
        Path(target).unlink(missing_ok=True)
        raise


def frame_range(frames, rate, start_s, duration_s):
    if (not math.isfinite(start_s) or not math.isfinite(duration_s)
            or start_s < 0 or duration_s < 0):
        raise ValueError('分段起始时间和时长须为非负数')
    total_s = frames / rate
    if start_s >= total_s:
        raise ValueError('起始时间超出录制时长')
    lo = math.ceil(start_s * rate - 1e-7)
    hi = frames if duration_s == 0 or duration_s >= total_s - start_s else min(
        frames, math.ceil((start_s + duration_s) * rate - 1e-7))
    if hi - lo < 100:
        raise ValueError('查看范围超出录制时长或不足 100 帧，请调整起始时间和时长')
    return lo, hi
