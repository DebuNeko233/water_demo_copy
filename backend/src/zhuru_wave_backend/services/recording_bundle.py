"""异常录制使用标准 tar + Zstd，只按白名单解包到私有临时目录。"""
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import tarfile
import tempfile

import numpy as np
import zstandard as zstd

from .collector_recording import HEADER
from .collector_csv import CHANNELS

SUFFIXES = ('.zst', '.zstd', '.tzst')
MAX_ARCHIVE = 64 << 20
MAX_IMPORT = 1 << 30
_ALLOWED = re.compile(r'part_[0-9]{1,16}\.zwraw|metadata\.json|crt_display_settings\.json|'
                      r'(?:capture|source)_index\.bin|scope\.json|incident\.json|samples\.f64')


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def pack_event(row, info, values, ttl, index, display):
    """按物理通道顺序保存采样，游标复核时保留原始精度。"""
    wave = info['wave']
    p = info['profile']['projection']
    roles = [p.get('scan_channel', 'X1'), p.get('beam_channel', 'Y1')]
    data = [values[:, 1], values[:, 2]]
    if ttl is not None:
        roles.append(p['ttlb_channel'])
        data.append(ttl)
    order = sorted(range(len(roles)), key=lambda i: CHANNELS.index(roles[i]))
    names = [''] * 4
    for i, role in enumerate(roles):
        names[CHANNELS.index(role)] = ('SCAN', 'BEAM', 'TTLB')[i]
    mask = sum(1 << CHANNELS.index(ch) for ch in roles)
    count, rate = len(values), wave['rate']
    stamp = int(datetime.fromisoformat(row['at']).timestamp()*1000)
    header = HEADER.pack(b'ZWRAW01\0', 1, mask, len(data), 1, rate, 0, count, stamp, bytes(8))
    raw = np.column_stack([data[i] for i in order]).astype('<f4', copy=False)
    if not np.isfinite(raw).all():
        raise ValueError('Invalid incident samples')
    meta = dict(format='zwraw-v1', incident_version=1, first_sample=wave['first'],
                canonical_unit='V', channel_names=names, channel_mask=mask,
                actual_rate_hz=rate, total_frames=count, start_unix_ms=stamp,
                source=p.get('origin', 'incident'), complete=not wave['truncated'],
                continuity=p.get('continuity') or ('UNVERIFIED' if info['continuity_unverified'] else 'CONTINUOUS'),
                segments=[dict(file='part_0001.zwraw', start_index=0, frames=count)],
                bounds=[p[k] for k in ('scan_min', 'scan_max', 'beam_min', 'beam_max')],
                raw_window_s=p['raw_window_s'], break_offsets=wave.get('breaks', []))
    if p.get('volts_per_div'):
        meta['hardware_volts_per_div'] = p['volts_per_div']
    files = {'part_0001.zwraw': header + raw.tobytes(), 'metadata.json': _json(meta),
             'incident.json': _json(dict(at=row['at'], source=row['source'], **info))}
    # 采集器原生值是 f32，时间由样点序号恢复。仅 CSV 和模拟源额外保留精确时间和双精度读数。
    if 'scan_channel' not in p:
        files['samples.f64'] = values.astype('<f8', copy=False).tobytes()
    if display:
        files['scope.json'] = _json(display)
    if index:
        files['capture_index.bin'] = b'ZWIDX01\0' + np.asarray(index, dtype='<u8').tobytes()
    if sum((len(payload)+511)//512 + 1 for payload in files.values())*512 + 10240 > MAX_ARCHIVE:
        raise ValueError('异常证据超过读取上限')
    output = BytesIO()
    # 两个工作线程共享处理队列，每个任务只在当前线程压缩，避免 Zstd 再启动工作线程。
    compressor = zstd.ZstdCompressor(level=3, threads=0, write_checksum=True)
    with compressor.stream_writer(output, closefd=False) as stream:
        with tarfile.open(fileobj=stream, mode='w|', format=tarfile.USTAR_FORMAT) as tar:
            for name, payload in files.items():
                entry = tarfile.TarInfo(name)
                entry.size = len(payload)
                tar.addfile(entry, BytesIO(payload))
    return output.getvalue()


def _decode(src, dst, limit):
    # 分别限制解码窗口和累计输出量，包含 tar 填充。
    decoder = zstd.ZstdDecompressor(max_window_size=64 << 20).decompressobj()
    try:
        while block := src.read(512):
            if decoder.eof:
                raise ValueError('压缩文件包含多余数据')
            chunk = decoder.decompress(block)
            if decoder.unused_data or dst.tell()+len(chunk) > limit:
                raise ValueError('压缩包超出解压上限或包含多余数据')
            dst.write(chunk)
        if not decoder.eof:
            raise ValueError('压缩文件不完整')
    except zstd.ZstdError as exc:
        raise ValueError('Zstd 压缩数据损坏') from exc
    dst.seek(0)


def _members(stream):
    seen = set()
    try:
        with tarfile.open(fileobj=stream, mode='r:') as archive:
            for item in archive:
                if (not item.isfile() or item.sparse is not None or not _ALLOWED.fullmatch(item.name)
                        or item.name in seen or item.size < 0 or len(seen) >= 10008):
                    raise ValueError('压缩包文件名、类型或数量无效')
                seen.add(item.name)
                with archive.extractfile(item) as file:
                    yield item.name, file
    except (tarfile.TarError, EOFError, OverflowError) as exc:
        raise ValueError('录制压缩包格式无效') from exc


def read_event(payload, *, detail):
    stream = BytesIO()
    _decode(BytesIO(payload), stream, MAX_ARCHIVE)
    wanted = {'samples.f64', 'metadata.json', 'part_0001.zwraw'}
    if detail:
        wanted.add('scope.json')
    parts = {name: f.read() for name, f in _members(stream) if name in wanted}
    data = parts.get('samples.f64')
    if data is None:
        meta = json.loads(parts['metadata.json'])
        names = [name for name in meta['channel_names'] if name]
        samples = np.frombuffer(parts['part_0001.zwraw'], dtype='<f4', offset=HEADER.size)
        samples = samples.reshape(meta['total_frames'], len(names))
        first = meta['first_sample']
        times = np.arange(first, first+len(samples)) / meta['actual_rate_hz']
        data = np.column_stack((times, samples[:, names.index('SCAN')],
                                samples[:, names.index('BEAM')])).astype('<f8', copy=False).tobytes()
    return data, json.loads(parts['scope.json']) if 'scope.json' in parts else None


@contextmanager
def recording_path(selected):
    """导入完成或回放句柄淘汰后清理临时录制。"""
    if not selected or Path(selected).suffix.lower() not in SUFFIXES:
        yield selected
        return
    path = Path(selected)
    if (not path.is_absolute() or path.is_symlink() or path.parent.is_symlink()
            or not path.is_file() or path.stat().st_size > MAX_IMPORT):
        raise ValueError('录制压缩包路径无效或超过 1 GiB')
    with tempfile.TemporaryDirectory(prefix='zhuru-record-') as directory:
        root = Path(directory)
        with path.open('rb') as source, tempfile.TemporaryFile() as stream:
            _decode(source, stream, MAX_IMPORT)
            single = stream.read(8) == b'ZWRAW01\0'
            stream.seek(0)
            if single:
                target = root/'part_0001.zwraw'
                with target.open('xb') as out:
                    shutil.copyfileobj(stream, out)
            else:
                target = root/'metadata.json'
                for name, file in _members(stream):
                    if name in ('samples.f64', 'scope.json', 'incident.json'):
                        continue
                    with (root/name).open('xb') as out:
                        shutil.copyfileobj(file, out)
                if not target.is_file():
                    raise ValueError('录制包缺少 metadata.json')
        yield str(target)
