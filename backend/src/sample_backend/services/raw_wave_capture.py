"""把同步原始采样映射到固定像素坐标，复用原有播放与七区域检测。"""

import cv2
import numpy as np
from loguru import logger

from .raw_signal_simulation import generate
from .raw_signal_detection import validate
from .raw_signal_file import MAX_FILE_SAMPLES
from .recording_session import RecordingSession
from .waveform_pipeline import WaveformPipeline
from .water_session import InvalidFrame
from sample_backend.core.config import data_directory


class RawWaveCapture:
    width, height = WaveformPipeline.width, WaveformPipeline.height

    def __init__(self, source, *, calibration_data=None):
        self.source = source
        base = 0
        self.continuity_unverified = False
        self.recording = None
        if calibration_data is not None:
            self.data = calibration_data.copy()
        elif source.kind == 'demo':
            self.data = generate(source.demo_case, source.demo_seed,
                                 source.demo_duration, source.demo_sample_rate)
        else:
            try:
                with np.load(data_directory() / 'video' / 'raw' / (source.raw_id + '.npz'),
                             allow_pickle=False) as saved:
                    if 'zwraw' in saved.files and bool(saved['zwraw']):
                        self.recording = RecordingSession(
                            data_directory() / 'video' / 'raw' / (source.raw_id + '.zwraw'),
                            source)
                    else:
                        self.data = saved['data']
                        base = int(saved['base']) if 'base' in saved.files else 0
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
        self.pipeline = WaveformPipeline(source, self.duration_s, recording=self.recording,
                                         data=getattr(self, 'data', None), base=base,
                                         lo=getattr(self, 'recording_lo', 0),
                                         hi=getattr(self, 'recording_hi', None),
                                         unverified=self.continuity_unverified)
        self.fps, self.frame_count = self.pipeline.fps, self.pipeline.count
        self.trace_enabled = True
        self.trace_error_reported = False
        self.summary = None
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
        self.pipeline.previous = None
        self.index = max(0, min(self.frame_count - 1, int(value)))
        return True

    def release(self):
        self.opened = False
        if self.recording is not None:
            self.recording.close()

    def advance(self):
        if not self.opened or self.index >= self.frame_count:
            return False
        window = self.pipeline.window(self.index)
        changed = self.pipeline.project(window)
        self.summary = self.pipeline.summarize(window)
        if self.trace_enabled:
            try:
                self.summary.update(self.pipeline.dual_trace(self.index))
            except Exception:
                if not self.trace_error_reported:
                    logger.warning('Waveform diagnostic failed: multi_trace')
                    self.trace_error_reported = True
                self.summary['trace_state'] = 'error'
        else:
            self.summary['trace_state'] = 'disabled'
        self.summary['geometry_updated'] = changed
        self.index += 1
        return True

    def preview(self):
        frame = np.zeros((self.height, self.width, 3), np.uint8)
        frame[:, :, 1] = self.pipeline.trace * 255
        return frame

    def read(self):
        if not self.advance():
            return False, None
        return True, self.preview()
