"""把同步原始采样映射到固定像素坐标，复用原有播放与七区域检测。"""
import math

import cv2
import numpy as np

from .raw_signal_simulation import generate
from .raw_signal_detection import validate
from .raw_signal_file import MAX_FILE_SAMPLES
from .collector_recording import CollectorRecording, BLOCK_FRAMES
from .water_session import InvalidFrame
from sample_backend.core.config import data_directory


class RawWaveCapture:
    width, height, fps = 640, 480, 25.0

    def __init__(self, source):
        self.source = source
        self.continuity_unverified = False
        self.recording = None
        if source.kind == 'demo':
            self.data = generate(source.demo_case, source.demo_seed,
                                 source.demo_duration, source.demo_sample_rate)
        else:
            try:
                with np.load(data_directory() / 'video' / 'raw' / (source.raw_id + '.npz'),
                             allow_pickle=False) as saved:
                    if 'zwraw' in saved.files and bool(saved['zwraw']):
                        self.recording = CollectorRecording(
                            data_directory() / 'video' / 'raw' / (source.raw_id + '.zwraw'),
                            source.scan_channel, source.beam_channel, source.ttlb_channel)
                    else:
                        self.data = saved['data']
                    self.continuity_unverified = bool(saved['collector'])
            except (OSError, ValueError, KeyError) as exc:
                if self.recording is not None:
                    self.recording.close()
                raise InvalidFrame('请在设置中重新导入数据文件') from exc
        if self.recording is not None:
            try:
                self.recording_lo, self.recording_hi = self.recording.frame_range(
                    source.recording_start_s, source.recording_duration_s)
            except ValueError as exc:
                self.recording.close()
                raise InvalidFrame(str(exc)) from exc
            self.duration_s = (self.recording_hi - self.recording_lo) / self.recording.rate
        else:
            validate(self.data, allow_short=True, max_samples=MAX_FILE_SAMPLES)
            self.data[:, 0] -= self.data[0, 0]
            self.duration_s = float(self.data[-1, 0] + np.median(np.diff(self.data[:, 0])))
        self.frame_count = max(1, math.ceil(self.duration_s * self.fps))
        self.index = 0
        self.opened = True

    def isOpened(self):
        return self.opened

    def get(self, prop):
        return {cv2.CAP_PROP_FRAME_WIDTH: self.width, cv2.CAP_PROP_FRAME_HEIGHT: self.height,
                cv2.CAP_PROP_FPS: self.fps, cv2.CAP_PROP_FRAME_COUNT: self.frame_count,
                cv2.CAP_PROP_POS_FRAMES: self.index}.get(prop, 0)

    def set(self, prop, value):
        if prop != cv2.CAP_PROP_POS_FRAMES or not self.opened:
            return False
        self.index = max(0, min(self.frame_count - 1, int(value)))
        return True

    def release(self):
        self.opened = False
        if self.recording is not None:
            self.recording.close()

    def read(self):
        if not self.opened or self.index >= self.frame_count:
            return False, None
        # 固定滑窗与坐标量程，不随异常逐帧缩放。末尾保留完整窗口，避免密度骤降。
        start = min(self.index / self.fps, max(0., self.duration_s - self.source.raw_window_s))
        if self.recording is not None:
            # 不展开整条录制的时间列，也不把长录制全量转成float64。
            rec = self.recording
            lo = self.recording_lo + max(0, math.ceil(start * rec.rate - 1e-7))
            hi = min(self.recording_hi, self.recording_lo + math.ceil((start + self.source.raw_window_s) * rec.rate - 1e-7))
        else:
            lo, hi = np.searchsorted(self.data[:, 0], [start, start + self.source.raw_window_s])
        s = self.source
        mask = np.zeros((self.height, self.width), np.uint8)
        # 原生文件按块投影到同一画布；保留每个采样点，不抽点掩盖局部异常。
        for offset in range(int(lo), int(hi), BLOCK_FRAMES):
            end = min(offset + BLOCK_FRAMES, int(hi))
            points = (self.recording.values[offset:end, self.recording.columns].astype(np.float64)
                      if self.recording is not None else self.data[offset:end, 1:])
            if self.recording is not None and self.recording.ttlb_column is not None:
                # 现场 TTLB 低电平有效，只显示同一采样时刻的有效 XY 点。
                ttl = self.recording.values[offset:end, self.recording.ttlb_column]
                points = points[ttl < .2]
            inside = ((points[:, 0] >= s.scan_min) & (points[:, 0] <= s.scan_max)
                      & (points[:, 1] >= s.beam_min) & (points[:, 1] <= s.beam_max))
            points = points[inside]
            x = np.rint(24 + (points[:, 0] - s.scan_min) / (s.scan_max - s.scan_min) * 592).astype(int)
            y = np.rint(456 - (points[:, 1] - s.beam_min) / (s.beam_max - s.beam_min) * 432).astype(int)
            mask[y, x] = 255
        # 散点加固定一像素半径，不连接采集片段之间可能存在的空隙。
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))
        frame = np.zeros((self.height, self.width, 3), np.uint8)
        frame[mask != 0] = (0, 255, 0)
        self.index += 1
        return True, frame
