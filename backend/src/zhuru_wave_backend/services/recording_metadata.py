"""Wave Collector 原生录制的通道解析。只读所选目录的固定文件，绝不跟随 JSON 中的路径。"""
import json
import math
from pathlib import Path
import re

import numpy as np

from .collector_csv import CHANNELS
from .collector_recording import read_header, BLOCK_FRAMES

MAX_JSON_BYTES = 2 * 1024 * 1024
ROLES = {'scan_channel': ('X', 'SCAN'), 'beam_channel': ('Y', 'BEAM'),
         'ttlb_channel': ('TTLB', 'TTL')}


def _json(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'找不到有效的 {path.name}')
    try:
        with path.open('rb') as stream:
            data = stream.read(MAX_JSON_BYTES + 1)
        if len(data) <= MAX_JSON_BYTES:
            obj = json.loads(data.decode('utf-8-sig'))
            if isinstance(obj, dict):
                return obj
    except (OSError, ValueError, RecursionError):
        pass
    raise ValueError(f'{path.name} 格式无效或超过 2 MB')


def _segments(metadata):
    if metadata.get('format') != 'zwraw-v1' or metadata.get('canonical_unit', 'V') != 'V':
        raise ValueError('不支持的录制格式或电压单位')
    entries = metadata.get('segments')
    if not isinstance(entries, list) or not entries:
        raise ValueError('metadata.json 没有有效分段')
    parts = {}
    for entry in entries:
        name = entry.get('file') if isinstance(entry, dict) else None
        if (not isinstance(name, str) or not re.fullmatch(r'part_[0-9]{1,16}\.zwraw', name)
                or name in parts):
            raise ValueError('录制分段名称无效或重复')
        parts[name] = entry
    return parts


def _mapping(header, metadata, display):
    channels = header.channels
    names = metadata.get('channel_names', [])
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError('元数据通道名称无效')
    # 采集端通常保存全部四个物理通道，文件内则只存启用的列。
    if names and len(names) not in (4, len(channels)):
        raise ValueError('元数据通道数量与录制不符')
    labels = {ch: name.strip().upper() for ch, name in zip(
        CHANNELS if len(names) == 4 else channels, names) if ch in channels}
    mapping = {}
    for role, aliases in ROLES.items():
        hits = [ch for ch, label in labels.items() if label in aliases]
        if len(hits) > 1:
            raise ValueError('元数据有重复的通道角色，请手动核对')
        if hits:
            mapping[role] = hits[0]

    if display:
        if display.get('format') != 'nv6200a-crt-display-v1':
            raise ValueError('无法识别采集端显示配置')
        for role, field in [('scan_channel', 'xChannel'), ('beam_channel', 'yChannel'),
                            ('ttlb_channel', 'ttlChannel')]:
            if role == 'ttlb_channel':
                # 两路录制也可能保存了默认 CH3，不能凭这个索引开启消隐。
                if len(channels) == 2 or display.get('ttlMode') in ('unverified', 'off', 'disabled'):
                    mapping.pop(role, None)
                    continue
                if (display.get('ttlMode', 'active_low') != 'active_low'
                        or display.get('ttlThresholdV', .2) != .2 or display.get('ttlDelaySamples', 0) != 0):
                    raise ValueError('录制门控与低电平 0.2 V、零延迟不符，请核对后手动选择通道')
            if field not in display:
                continue
            index = display[field]
            if type(index) is not int or not 0 <= index < len(CHANNELS) or CHANNELS[index] not in channels:
                raise ValueError('显示配置指向未录制的通道')
            if role in mapping and mapping[role] != CHANNELS[index]:
                raise ValueError('元数据与显示配置的通道不一致，请手动核对')
            mapping[role] = CHANNELS[index]
    if not {'scan_channel', 'beam_channel'} <= mapping.keys():
        return None
    if len(set(mapping.values())) != len(mapping):
        raise ValueError('录制通道角色冲突，请手动核对')
    mapping.setdefault('ttlb_channel', '')
    return mapping


def _display_ranges(display):
    """显示中心和像素比例只用于建议固定视野，不再次缩放原始伏特值。"""
    ranges = {}
    for axis, dimension, name in [('X', 'Width', 'scan'), ('Y', 'Height', 'beam')]:
        center = display.get(f'center{axis}V')
        scale = display.get(f'pixelsPerV{axis}')
        size = display.get(f'raster{dimension}')
        if not all(type(v) in (int, float) and -1e6 <= v <= 1e6 for v in (center, scale, size)):
            continue
        if size < 1 or scale <= 0:
            continue
        radius = size / (2 * scale)
        low, high = round(center-radius, 6), round(center+radius, 6)
        if -1e6 <= low < high <= 1e6:
            ranges.update({name+'_min': low, name+'_max': high})
    return ranges


def session_headers(path, metadata):
    entries = _segments(metadata)
    first = None
    headers = []
    expected = 0
    for name, entry in entries.items():
        file = path.with_name(name)
        if file.is_symlink():
            raise ValueError('分段不能是链接')
        h = read_header(file, session=True)
        first = first or h
        if (h.start != expected or h.start != entry.get('start_index')
                or h.frames != entry.get('frames') or h.mask != metadata.get('channel_mask')
                or h.rate != first.rate or h.unix_ms != first.unix_ms):
            raise ValueError('会话分段不匹配、乱序、重叠或缺失')
        headers.append((file, h))
        expected += h.frames
    rate = metadata.get('actual_rate_hz')
    if (type(rate) not in (float, int) or not 0 < rate < 1e15
            or not math.isclose(first.rate, rate, rel_tol=1e-6)
            or expected != metadata.get('total_frames', expected)
            or expected < 100 or expected / first.rate > 86400):
        raise ValueError('会话采样率、总帧数或时长无效')
    return headers, expected


def capture_index(path, frames):
    if path.is_symlink():
        raise ValueError('采集索引不能是链接')
    if not path.exists():
        return None
    if type(frames) is not int or not 0 < frames < 2**63:
        raise ValueError('采集索引需要录制总帧数')
    size = path.stat().st_size
    if not path.is_file() or size < 32 or (size-8) % 24 or (size-8)//24 > frames:
        raise ValueError('采集索引长度异常')
    with path.open('rb') as stream:
        if stream.read(8) != b'ZWIDX01\0':
            raise ValueError('采集索引版本不支持')
    index = np.memmap(path, dtype='<u8', mode='r', offset=8, shape=((size-8)//24, 3))
    expected = 0
    try:
        for offset in range(0, len(index), BLOCK_FRAMES):
            piece = index[offset:offset+BLOCK_FRAMES]
            start, count = piece[:, 0], piece[:, 1]
            if (int(start[0]) != expected or np.any(count == 0) or np.any(count > frames)
                    or np.any(start > frames-count) or np.any(start[1:] != start[:-1]+count[:-1])):
                raise ValueError('采集窗口索引缺失或重叠')
            expected = int(start[-1]) + int(count[-1])
        if expected != frames:
            raise ValueError('采集索引未覆盖整次录制')
        return index
    except Exception:
        index._mmap.close()
        raise


def inspect_recording(selected, part=None, *, manual=False):
    """清单和清单内任一分段共用整次录制时间轴。显式指定文件名时才选单段。"""
    path = Path(selected)
    manifest = path.name.lower() == 'metadata.json'
    if not path.is_absolute() or (not manifest and path.suffix.lower() != '.zwraw'):
        raise ValueError('请选择 metadata.json 或 .zwraw 文件')
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('录制路径不能是链接')
    meta_path = path if manifest else path.with_name('metadata.json')
    display_path = path.with_name('crt_display_settings.json')
    metadata, parts, display = {}, {}, {}
    if manifest or meta_path.exists() or meta_path.is_symlink():
        try:
            metadata = _json(meta_path)
            parts = _segments(metadata)
        except ValueError:
            # 兼容旧的手动通道恢复操作。损坏的清单绝不用于枚举其他文件。
            if manifest or not manual or part is not None:
                raise
            metadata = {}
        if parts and not manifest and path.name not in parts:
            raise ValueError('所选文件与同目录 metadata.json 不匹配')
    if part is not None and not parts:
        raise ValueError('指定分段或整次录制需要同目录的 metadata.json')

    whole = bool(parts) and part in (None, '*')
    if whole:
        headers, total = session_headers(meta_path, metadata)
        ix = capture_index(path.with_name('capture_index.bin'), total)
        if ix is not None:
            ix._mmap.close()
        path, header = headers[0]
    else:
        if parts:
            if part not in parts:
                raise ValueError('分段不在当前录制清单中')
            path = path.with_name(part)
            if path.is_symlink():
                raise ValueError('录制分段不能是链接')
        header = read_header(path)
    if metadata:
        entry = parts[path.name]
        rate = metadata.get('actual_rate_hz')
        if (header.mask != metadata.get('channel_mask') or type(rate) not in (int, float)
                or not 0 < rate < 1e15 or not math.isclose(header.rate, rate, rel_tol=1e-6)
                or header.start != entry.get('start_index') or header.frames != entry.get('frames')):
            raise ValueError('分段头与元数据的通道、采样率或采样范围不符')
    if not manual and display_path.exists():
        display = _json(display_path)
    mapping = None if manual else _mapping(header, metadata, display)
    ranges = _display_ranges(display) if mapping else {}
    bounds = metadata.get('bounds')
    if (metadata.get('incident_version') == 1 and mapping and not ranges and isinstance(bounds, list) and len(bounds) == 4
            and all(type(v) in (int, float) and -1e6 <= v <= 1e6 for v in bounds)
            and bounds[0] < bounds[1] and bounds[2] < bounds[3]):
        ranges = dict(zip(('scan_min','scan_max','beam_min','beam_max'), bounds))
    return path, {
        'parts': list(parts), 'part': '*' if whole else path.name,
        'rate_hz': header.rate, 'duration_s': (total if whole else header.frames)/header.rate,
        'channels': header.channels, 'mapping': mapping,
        'ranges': ranges,
    }
