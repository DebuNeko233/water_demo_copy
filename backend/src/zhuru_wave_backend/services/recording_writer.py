"""录制文件格式与提交。清单是唯一完成标志，写入中的文件不供回放。"""

import json
import os
import shutil
import struct
import subprocess
from contextlib import ExitStack
from pathlib import Path

from .acquisition import MAX_BLOCK_SIZE
from .collector_csv import CHANNELS
from .collector_recording import HEADER, read_header
from .live_wave_capture import VOLTS

WRITER = (
    Path(__file__)
    .resolve()
    .with_name('zv_writer.exe' if os.name == 'nt' else 'zv_writer')
)
SEGMENT_BYTES = 128 * 1024**2
RESERVE = 64 * 1024**2
WRITER_ROWS = 4096  # 原生写盘管道的包长，与设备触发长度无关。


def check_space(root):
    if shutil.disk_usage(root).free < RESERVE:
        raise OSError(28, 'Insufficient recording space')


def sync(file):
    file.flush()
    os.fsync(file.fileno())


class ArchiveWriter:
    def __init__(self, root, source, mask, segment_bytes=SEGMENT_BYTES):
        self.root, self.source, self.mask = root, source, mask
        self.segment_bytes = segment_bytes
        self.parts = []
        self.frames = self.part_rows = self.written = self.blocks = 0
        self.next_check = 0
        self.rate = self.start_ms = None
        self.first_rows = self.last_host_ms = 0
        self.uniform_blocks = True
        self.host_clock_valid = True
        self.previous = self.part = self.proc = None
        self.last_received = None
        self.breaks = []
        self.files = ExitStack()

    def __enter__(self):
        if self.root.parent.is_symlink():
            raise ValueError('Invalid recording root')
        self.root.mkdir(parents=True, mode=0o700, exist_ok=False)
        check_space(self.root)
        try:
            self.index = self.files.enter_context(
                (self.root / 'capture_index.bin').open('xb')
            )
            self.index.write(b'ZWIDX01\0')
            self.origin = self.files.enter_context(
                (self.root / 'source_index.bin').open('xb')
            )
            self.origin.write(b'ZVORG01\0')
            if WRITER.is_file() and os.environ.get('ZEBO_DISABLE_NATIVE') != '1':
                self.proc = subprocess.Popen(
                    [str(WRITER)],
                    cwd=self.root,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            return self
        except BaseException:
            self.files.close()
            raise

    def __exit__(self, *_):
        try:
            if self.proc:
                if self.proc.poll() is None:
                    self.proc.kill()
                self.proc.wait()
                self.proc.stdout.close()
                try:
                    self.proc.stdin.close()
                except BrokenPipeError:
                    pass
            if self.part:
                self.part.close()
        finally:
            self.files.close()

    def _header(self, count):
        return HEADER.pack(
            b'ZWRAW01\0',
            1,
            self.mask,
            self.mask.bit_count(),
            1,
            self.rate,
            self.frames - self.part_rows,
            count,
            self.start_ms,
            bytes(8),
        )

    def at_limit(self, chunk):
        # 与回读器的 24 小时、分段数和 2 MiB 清单限制保持兼容。
        split = (
            self.part_rows * self.mask.bit_count() * 4 + chunk.samples.nbytes
            > self.segment_bytes
        )
        return (
            self.frames + len(chunk.samples) > chunk.rate * 86400
            or (split and len(self.parts) >= 9999)
            or len(self.breaks) >= 50000
        )

    def _begin(self):
        if len(self.parts) >= 10000:
            raise ValueError('Too many segments')
        self.path = self.root / f'part_{len(self.parts) + 1:04d}.zwraw'
        self.temp = self.path.with_suffix('.zwraw.tmp')
        if self.proc:
            self.proc.stdin.write(self._header(0))
        else:
            self.part = self.temp.open('xb', buffering=1024**2)
            self.part.write(self._header(0))

    def _finish(self):
        if not self.part_rows:
            return
        if self.proc:
            self.proc.stdin.write(bytes(4))
            self.proc.stdin.flush()
            if self.proc.stdout.read(1) != b'K':
                raise OSError('Writer terminated')
        else:
            self.part.seek(0)
            self.part.write(self._header(self.part_rows))
            sync(self.part)
            self.part.close()
            self.part = None
        self.temp.replace(self.path)
        header = read_header(self.path, session=True)
        if (
            header.frames != self.part_rows
            or header.start != self.frames - self.part_rows
        ):
            raise ValueError('Segment verification failed')
        self.parts.append(
            {
                'file': self.path.name,
                'start_index': header.start,
                'frames': header.frames,
            }
        )
        self.part_rows = 0

    def append(self, chunk, epoch):
        data = chunk.samples
        if (
            data.ndim != 2
            or data.shape[1] != self.mask.bit_count()
            or not data.flags.c_contiguous
            or data.dtype.str != '<f4'
            or not 0 < len(data) <= MAX_BLOCK_SIZE
        ):
            raise ValueError('Invalid recording buffer')
        if self.written >= self.next_check:
            check_space(self.root)
            self.next_check = self.written + 1024**2
        if self.rate is None:
            self.rate, self.start_ms = chunk.rate, chunk.host_ms
            self.first_rows = len(data)
        elif chunk.host_ms < self.last_host_ms:
            self.host_clock_valid = False
        self.last_host_ms = chunk.host_ms
        if self.rate != chunk.rate:
            raise ValueError('Sample rate changed')
        self.uniform_blocks &= len(data) == self.first_rows
        # 保留原始块起点和序号。文件内偏移单调，不表示跨触发物理连续。
        if self.previous and (
            self.previous != (epoch, chunk.sequence, chunk.start)
            or chunk.received - self.last_received > 0.5
        ):
            self.breaks.append(self.frames)
        self.last_received = chunk.received
        self.previous = (epoch, chunk.sequence + 1, chunk.start + len(data))
        if self.part_rows * data.shape[1] * 4 + data.nbytes > self.segment_bytes:
            self._finish()
        if not self.part_rows:
            self._begin()
        payload = memoryview(data).cast('B')
        if self.proc:
            # 与现有 zv_writer 兼容。大触发分包传输，文件分段和两份索引始终按原触发写一次。
            packet_size = WRITER_ROWS * data.shape[1] * data.itemsize
            for offset in range(0, data.nbytes, packet_size):
                packet = payload[offset:offset + packet_size]
                self.proc.stdin.write(struct.pack('<I', len(packet)))
                self.proc.stdin.write(packet)
        else:
            self.part.write(payload)
        self.index.write(struct.pack('<QQQ', self.frames, len(data), chunk.host_ms))
        self.origin.write(struct.pack('<QQQ', chunk.sequence, chunk.start, epoch))
        self.frames += len(data)
        self.written += data.nbytes
        self.part_rows += len(data)
        self.blocks += 1

    def commit(self, reason, pre_blocks):
        if self.frames < 100:
            raise ValueError('No complete recording')
        self._finish()
        if self.proc:
            self.proc.stdin.close()
            if self.proc.wait(timeout=3):
                raise OSError('Native writer failed')
        for file in (self.index, self.origin):
            sync(file)
            if file.tell() != 8 + 24 * self.blocks:
                raise ValueError('Index length mismatch')
            file.close()
        s = self.source
        hardware = s.kind == 'hantek'
        names = [''] * 4
        if hardware:
            for ch, name in [
                (s.scan_channel, 'SCAN'),
                (s.beam_channel, 'BEAM'),
                (s.ttlb_channel, 'TTLB'),
            ]:
                if ch:
                    names[CHANNELS.index(ch)] = name
        else:
            names[:2] = ['SCAN', 'BEAM']
        info = {
            'format': 'zwraw-v1',
            'canonical_unit': 'V',
            'source': 'hantek_sdk_direct_normal' if hardware else 'live_demo',
            'continuity': 'UNVERIFIED' if hardware else 'SIMULATED',
            'display_unit': 'V' if hardware else 'a.u.',
            'start_unix_ms': self.start_ms,
            'channel_mask': self.mask,
            'channel_names': names,
            'actual_rate_hz': self.rate,
            'requested_rate_hz': s.device_rate if hardware else s.demo_sample_rate,
            'total_frames': self.frames,
            'segments': self.parts,
            'blocks': self.blocks,
            'pre_blocks': pre_blocks,
            'break_offsets': self.breaks,
            'stop_reason': reason,
            'complete': not reason,
            'raw_window_s': s.raw_window_s,
            'display_window_ms': s.capture_window_ms if hardware else round(s.raw_window_s * 1000),
            'bounds': [s.scan_min, s.scan_max, s.beam_min, s.beam_max],
        }
        if hardware:
            # Use the same first-to-last completion interval as zw_probe --index.
            # Initial samples arrived before the first timestamp. Include pre-roll
            # and elapsed gaps, never the final disk flush.
            span_ms = self.last_host_ms - self.start_ms
            if self.host_clock_valid and self.blocks > 1 and span_ms > 0:
                info.update(
                    host_span_ms=span_ms,
                    recorded_time_pct=100_000 * (self.frames - self.first_rows)
                    / self.rate
                    / span_ms,
                )
            info.update(
                requested_block_size=s.device_block_size,
                actual_block_size=self.first_rows if self.uniform_blocks else None,
                hardware_range_indices=s.device_ranges,
                hardware_volts_per_div=[VOLTS[n] for n in s.device_ranges],
            )
        else:
            info.update(scenario=s.demo_case, seed=s.demo_seed)
        path = self.root / 'metadata.tmp'
        with path.open('x', encoding='utf-8') as out:
            json.dump(info, out, allow_nan=False)
            sync(out)
        if path.stat().st_size > 2 * 1024**2:
            raise ValueError('Manifest exceeds supported size')
        path.replace(self.root / 'metadata.json')
