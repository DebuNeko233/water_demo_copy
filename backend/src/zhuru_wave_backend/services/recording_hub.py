"""接收端分发。锁内只转交不可变块和状态，写盘、等待子进程均在锁外。"""

import errno
import struct
import subprocess
import time
from collections import deque
from threading import Condition, Thread
from uuid import uuid4

from loguru import logger

from .recording_writer import ArchiveWriter
from .wave_storage import output_folder

MAX_PENDING_BYTES = 96 * 1024**2


class RecordingHub:
    def __init__(self, root, *, capacity=2048, storage=None):
        self.storage = storage
        self.root = root
        self.cv = Condition()
        self.reader = self.worker = None
        self.serial = 0
        self.recent = deque(maxlen=64)
        self.pending = deque()
        self.max_blocks = self.capacity = capacity
        self.info = {
            'state': 'idle',
            'id': '',
            'frames': 0,
            'blocks': 0,
            'reason': '',
            'gaps': 0,
            'pre_blocks': 0,
            'native': False,
        }

    def attach(self, reader):
        with self.cv:
            self.recent.clear()
            self.reader = reader
            # 录制按触发排队。8K 三通道每块占 96 KiB，不能沿用 4K 的队列深度。
            self.capacity = self.max_blocks
            if reader.hardware:
                block_bytes = reader.source.device_block_size * reader.mask.bit_count() * 4
                self.capacity = min(self.capacity, MAX_PENDING_BYTES // block_bytes)
            reader.recorder = self

    def detach(self, reader):
        with self.cv:
            if reader is self.reader:
                self.reader = None
                self.recent.clear()
                self._finish('source_closed')

    def _disconnected(self):
        return self.reader is not None and self.reader.offline

    def _finish(self, reason):
        if self.info['state'] == 'recording':
            if not reason and self._disconnected():
                reason = 'acquisition_gap'
            self.info.update(state='stopping', reason=reason)
            self.cv.notify_all()

    def offer(self, reader, chunk):
        with self.cv:
            if self.reader is not reader:
                return
            item = (chunk, reader.restarts)
            if self.recent and self.recent[-1][0].rate != chunk.rate:
                self.recent.clear()
                self._finish('rate_changed')
            self.recent.append(item)
            self.serial += 1
            if self.info['state'] != 'recording':
                return
            if len(self.pending) >= self.capacity:
                self._finish('queue_full')
                return
            self.pending.append(item)
            self.cv.notify()

    def latest(self, reader, after):
        """只借用最新的只读块。显示不消费检测或录制队列。"""
        with self.cv:
            if reader is not self.reader or reader.stop.is_set():
                raise ValueError('实时来源已变化')
            if reader.offline:
                return {'offline': True}
            if not self.recent or self.serial == after:
                return None
            block, epoch = self.recent[-1]
            if epoch != reader.restarts:
                return None
            source = reader.source
            mapping = [source.scan_channel, source.beam_channel, source.ttlb_channel]
            return dict(serial=self.serial, mask=reader.mask, epoch=epoch,
                        mapping=mapping if reader.hardware else ['X1', 'Y1', ''],
                        hardware=reader.hardware, rate=block.rate, start=block.start,
                        frames=len(block.samples), values=block.samples)

    def start(self, reader, pre):
        with self.cv:
            if self.reader is not reader or reader.stop.is_set() or reader.offline:
                raise ValueError('当前没有可录制的实时来源')
            if self.info['state'] in ('recording', 'stopping'):
                raise ValueError('已有录制正在进行或收尾')
            if pre:
                cutoff = time.monotonic() - 1
                self.pending.extend(
                    item
                    for item in list(self.recent)[-self.capacity :]
                    if item[0].received >= cutoff and item[1] == reader.restarts
                )
            self.info = {
                'state': 'recording',
                'id': uuid4().hex,
                'frames': 0,
                'blocks': 0,
                'gaps': 0,
                'reason': '',
                'pre_blocks': len(self.pending),
                'native': False,
            }
            self.worker = Thread(
                target=self._write,
                # 开始录制时固定目录，切换设置不拆分已经在写的会话。
                args=(reader.source, reader.mask, self.storage.current if self.storage else None),
                daemon=True,
                name='ZeboVision-Recording',
            )
            self.worker.start()
            return self.status()

    def stop(self, key):
        with self.cv:
            if self.info['id'] != key or self.info['state'] != 'recording':
                raise ValueError('录制已结束或编号已变化')
            self._finish('')
            return self.status()

    def status(self):
        with self.cv:
            return dict(
                self.info,
                hardware_connected=self.reader is not None and self.reader.source.kind == 'hantek',
                queued=len(self.pending),
                capacity=self.capacity,
                disconnected=self._disconnected() and self.info['state'] == 'recording',
            )

    def _write(self, source, mask, location=None):
        state = 'error'
        reason = 'write_failed'
        try:
            root = output_folder(location, 'recordings') if location else self.root
            with ArchiveWriter(root / self.info['id'], source, mask) as writer:
                while True:
                    with self.cv:
                        self.cv.wait_for(
                            lambda: self.pending or self.info['state'] != 'recording'
                        )
                        if not self.pending:
                            break
                        item = self.pending.popleft()
                    if writer.at_limit(item[0]):
                        with self.cv:
                            self._finish('archive_limit')
                            self.info['reason'] = 'archive_limit'
                            self.pending.clear()
                        break
                    writer.append(*item)
                    with self.cv:
                        self.info.update(
                            frames=writer.frames,
                            blocks=writer.blocks,
                            native=bool(writer.proc),
                            gaps=len(writer.breaks),
                        )
                reason = self.info['reason']
                if not reason and source.kind == 'hantek' and writer.breaks:
                    reason = 'acquisition_gap'
                if not writer.frames:
                    reason = 'empty'
                else:
                    writer.commit(reason, self.info['pre_blocks'])
                    state = 'partial' if reason else 'complete'
        except (
            OSError,
            ValueError,
            TypeError,
            OverflowError,
            struct.error,
            subprocess.SubprocessError,
        ) as exc:
            reason = (
                'disk_full'
                if getattr(exc, 'errno', None)
                in (errno.ENOSPC, getattr(errno, 'EDQUOT', -1))
                else 'write_failed'
            )
            logger.error('Recording failed: {}', reason)
        finally:
            with self.cv:
                self.pending.clear()
                self.info.update(state=state, reason=reason)
                self.cv.notify_all()

    def shutdown(self):
        with self.cv:
            self._finish('')
            worker = self.worker
        if worker:
            worker.join(timeout=4)
            if worker.is_alive():
                logger.error('Recording finalization timed out')
