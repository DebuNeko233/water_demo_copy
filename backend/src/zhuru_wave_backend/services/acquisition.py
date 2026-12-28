"""实时输入。原始电压仅在采集子进程和后端之间流动。"""
from collections import deque
from dataclasses import dataclass
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time

import numpy as np
from loguru import logger

from .collector_csv import CHANNELS
from .raw_signal_simulation import generate
from .wave_errors import InvalidFrame

MAX_BLOCK_SIZE = 8192
STALE_S = .5
# 允许同时保留一个正在复核的原始秒窗和下一个秒窗。实际按需分配。
CATCH_UP_S = 2.
HARDWARE_QUEUE_POINTS = 160 * MAX_BLOCK_SIZE
HEADER = struct.Struct('<4sIIIQQQd')
DRIVER = Path(__file__).resolve().with_name('hantek') / 'zv_capture.exe'
CAPTURE_DLLS = ('HTHardDll.dll', 'HTSoftDll.dll', 'HTDisplayDll.dll', 'MeasDll.dll')
WINDOWS = sys.platform == 'win32'


def check_capture():
    # 文件随仓库分发，在非 Windows 平台不能启动子进程重试。
    if not WINDOWS:
        raise InvalidFrame('HT6004BX 实时采集需要 Windows x64，当前可使用录制回放或实时模拟')
    for name in (DRIVER.name, *CAPTURE_DLLS):
        if not DRIVER.with_name(name).is_file():
            raise InvalidFrame(f'HT6004BX 采集组件缺少 {name}，请恢复 services/hantek 目录')


@dataclass(frozen=True)
class Chunk:
    sequence: int
    start: int
    rate: float
    samples: np.ndarray
    host_ms: int
    received: float


def _read(pipe, size):
    data = pipe.read(size)
    if len(data) != size:
        raise EOFError('短读或采集进程结束')
    return data


def decode(pipe, mask, expected_rows=None):
    magic, version, channels, rows, seq, start, host, rate = HEADER.unpack(_read(pipe, HEADER.size))
    if (magic != b'ZVB1' or version != 1 or channels != mask or not 1 <= rows <= MAX_BLOCK_SIZE
            or (expected_rows is not None and rows != expected_rows)
            or not 100 <= rate <= 1e9 or start > 2**63-rows or host > 2**53):
        raise ValueError('采集块头无效')
    samples = np.frombuffer(_read(pipe, rows*mask.bit_count()*4), dtype='<f4').reshape(rows, -1)
    if not np.isfinite(samples).all():
        raise ValueError('采集电压无效')
    return Chunk(seq, start, rate, samples, host, time.monotonic())


def simulated(source, stop):
    rate = source.demo_sample_rate
    values = generate(source.demo_case, source.demo_seed, source.demo_duration, rate)
    data = np.ascontiguousarray(values[:, 1:3], dtype='f4')
    data.flags.writeable = False
    # 每轮重新开始，首块序号归零，让消费端识别循环缝隙。
    size = round(rate * min(1/30, source.raw_window_s))
    due = time.monotonic()
    while not stop.is_set():
        for seq, start in enumerate(range(0, len(data), size)):
            part = data[start:start+size]
            due += len(part)/rate
            if stop.wait(max(0, due-time.monotonic())):
                return
            yield Chunk(seq, start, rate, part, time.time_ns()//1_000_000, time.monotonic())


class Acquisition:
    """采集从不等待检测。满队列保留最新块，以丢弃计数和序号共同判定缺口。"""
    def __init__(self, source, capacity=None):
        if capacity is None:
            # 只在触发仍持续到达时给检测线程留出追赶空间，容量按每通道点数计。
            capacity = HARDWARE_QUEUE_POINTS // source.device_block_size if source.kind == 'hantek' else 16
        if capacity < 1:
            raise ValueError('检测队列容量必须大于零')
        self.source = source
        self.hardware = source.kind == 'hantek'
        names = (source.scan_channel, source.beam_channel, source.ttlb_channel)
        self.mask = sum(1 << CHANNELS.index(ch) for ch in names if ch) if self.hardware else 3
        self.cv = threading.Condition()
        self.stop = threading.Event()
        self.pending = deque(maxlen=capacity)
        self.received_blocks = self.queue_peak = self.restarts = 0
        self.dropped_full = self.dropped_expired = self.dropped_restart = 0
        self.offline = False
        self.recorder = None
        self.process = None
        self.worker = threading.Thread(target=self._run, name='ZeboVision-Acquisition', daemon=True)

    def start(self):
        if self.hardware:
            check_capture()
        self.worker.start()

    def _device(self):
        args = [str(DRIVER), str(self.mask), str(self.source.device_rate),
                *(str(i) for i in self.source.device_ranges), str(self.source.device_block_size)]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, cwd=DRIVER.parent,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
            with self.cv:
                self.process = proc
                self.last_read = time.monotonic()
            try:
                while not self.stop.is_set():
                    chunk = decode(proc.stdout, self.mask, self.source.device_block_size)
                    self.last_read = time.monotonic()
                    yield chunk
            finally:
                with self.cv:
                    self.process = None
                if proc.poll() is None:
                    proc.kill()
                proc.wait()

    def _run(self):
        delay = .25
        while not self.stop.is_set():
            try:
                stream = self._device() if self.hardware else simulated(self.source, self.stop)
                for chunk in stream:
                    if self.stop.is_set():
                        return
                    self.publish(chunk)
                    delay = .25
                if self.stop.is_set():
                    return
            except Exception:
                if self.stop.is_set():
                    return
                if self.restarts == 0:
                    logger.warning('Wave acquisition interrupted, retrying')
            with self.cv:
                self.offline = True
                self.dropped_restart += len(self.pending)
                self.pending.clear()
                self.restarts += 1
                self.cv.notify_all()
            self.stop.wait(delay)
            delay = min(4., delay*2)

    def publish(self, chunk):
        # 录制在检测队列淘汰之前订阅，不在这里等待文件系统。
        if self.recorder is not None:
            self.recorder.offer(self, chunk)
        with self.cv:
            self.offline = False
            self.received_blocks += 1
            self.dropped_full += int(len(self.pending) == self.pending.maxlen)
            self.pending.append(chunk)
            self.queue_peak = max(self.queue_peak, len(self.pending))
            self.cv.notify()

    def take(self, timeout=.25):
        with self.cv:
            self.cv.wait_for(lambda: self.pending or self.stop.is_set(), timeout)
            if self.process is not None and time.monotonic()-self.last_read > 10:
                self.process.kill()
            # 区分算力短暂积压和采集停顿。新块还在到达时顺序消费，超限仍明确报告缺口。
            # 超过 500 ms 整队没有新数据时，不能用缓存的旧波形冒充当前画面。
            now = time.monotonic()
            fresh = self.hardware and self.pending and now - self.pending[-1].received <= STALE_S
            expiry = CATCH_UP_S if fresh else STALE_S
            while self.pending and now - self.pending[0].received > expiry:
                self.pending.popleft()
                self.dropped_expired += 1
            chunk = self.pending.popleft() if self.pending else None
            return chunk, self.stats()

    @property
    def dropped(self):
        return self.dropped_full + self.dropped_expired + self.dropped_restart

    def stats(self):
        with self.cv:
            # 出队后深度可能已经回落，保留入队峰值和各类丢块便于现场排查。
            return dict(queued=len(self.pending), capacity=self.pending.maxlen,
                        queue_peak=self.queue_peak, received_blocks=self.received_blocks,
                        dropped_full=self.dropped_full, dropped_expired=self.dropped_expired,
                        dropped_restart=self.dropped_restart,
                        dropped=self.dropped, restarts=self.restarts, offline=self.offline)

    def close(self):
        self.stop.set()
        if self.recorder is not None:
            self.recorder.detach(self)
        with self.cv:
            self.pending.clear()
            self.cv.notify_all()
            proc = self.process
            if proc is not None:
                # 优先用标准输入 EOF 请求设备子进程退出。
                proc.stdin.close()
        if self.worker.is_alive():
            self.worker.join(timeout=.5)
            if self.worker.is_alive() and proc is not None and proc.poll() is None:
                proc.kill()
            self.worker.join(timeout=1.5)
        if self.worker.is_alive():
            raise InvalidFrame('采集进程未停止，暂不允许重复打开设备')
