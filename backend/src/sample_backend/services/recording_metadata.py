"""Wave Collector 原生录制的通道解析。只读所选目录的固定文件，绝不跟随 JSON 中的路径。"""
import json
import math
from pathlib import Path
import re

from .collector_csv import CHANNELS
from .collector_recording import read_header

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


def inspect_recording(selected, part=None, *, manual=False):
    """预览和保存使用相同解析逻辑。直接选清单时仅允许选择清单中的本地分段。"""
    path = Path(selected)
    manifest = path.name.lower() == 'metadata.json'
    if not path.is_absolute() or (not manifest and path.suffix.lower() != '.zwraw'):
        raise ValueError('请选择 metadata.json 或 .zwraw 文件')
    meta_path = path if manifest else path.with_name('metadata.json')
    display_path = path.with_name('crt_display_settings.json')
    metadata, parts, display = {}, {}, {}
    if manifest or (not manual and meta_path.exists()):
        metadata = _json(meta_path)
        parts = _segments(metadata)
        if manifest:
            name = part if part is not None else next(iter(parts))
            if name not in parts:
                raise ValueError('分段不在当前录制清单中')
            path = path.with_name(name)
            if path.is_symlink():
                raise ValueError('录制分段不能是链接')
        if path.name not in parts:
            raise ValueError('所选文件与同目录 metadata.json 不匹配')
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
    return path, {
        'parts': list(parts) if manifest else [], 'part': path.name,
        'rate_hz': header.rate, 'duration_s': header.frames/header.rate,
        'channels': header.channels, 'mapping': mapping,
        'ranges': _display_ranges(display) if mapping else {},
    }
