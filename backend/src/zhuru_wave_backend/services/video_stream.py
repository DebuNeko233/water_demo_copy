"""波形会话负责按序分析采样窗，界面只接收数值轨迹和同窗结果。"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from copy import copy
from dataclasses import asdict, replace
from uuid import uuid4

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .incident_capture import IncidentCapture
from .wave_alarm import WaveAlarms
from .sample_check.stream import SampleStream
from .waveform_alignment import active_geometry, align_trace
from .point_tracking import PointTracker, preserve_guard
from .waveform_detection import WaveLayout, WaveSettings, WaveformDetector
from .wave_errors import InvalidFrame, SessionExpired
from .video_source import VideoSourceSettings, open_capture, LIVE_SOURCES, LIVE_WAVES
from .live_wave_capture import LiveWaveCapture
from .scope_data import DisplayWindow
from .calibration_view import bounds_of, calibration_snapshot


class VideoDimensionsMismatch(InvalidFrame):
    """The selected input does not match the ROI's original pixel grid."""

    def __init__(self, width: int, height: int, calibration: WaveLayout):
        self.width = width
        self.height = height
        self.calibration_width = calibration.width
        self.calibration_height = calibration.height
        super().__init__(
            f'波形 {width}×{height} 与标定 {calibration.width}×{calibration.height} '
            '分辨率不一致，请管理员重新标注')


Bounds = tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]


class ScopeView(BaseModel):
    """上一显示帧的视野和拟合状态，仅用于还原画面，不修改采样或检测配置。"""
    level: int = Field(ge=0, le=3, strict=True)
    bounds: Bounds | None = None
    previous: Bounds | None = None
    checked: FiniteFloat | None = None
    end: FiniteFloat | None = None
    min_height: FiniteFloat = Field(default=.05, ge=0)
    fitted_ratio: FiniteFloat | None = Field(default=None, ge=1.2, le=3)

    @model_validator(mode='after')
    def valid_view(self):
        for row in (self.bounds, self.previous):
            if row and not (row[0] < row[1] and row[2] < row[3] and
                            all(abs(v) <= 1e12 for v in row)):
                raise ValueError('无效显示范围')
        return self


class WaveVideoOpenInput(BaseModel):
    scope_view: ScopeView | None = None
    admin_token: str | None = Field(default=None, max_length=128)
    start_time_s: float = Field(default=0.0, ge=0.0, le=86400, allow_inf_nan=False)
    detecting: bool = False


class VideoNextInput(BaseModel):
    scope_view: ScopeView | None = None
    session_id: str = Field(min_length=1, max_length=64)
    batch_frames: int = Field(default=1, ge=1, le=6)


class VideoSeekInput(VideoNextInput):
    admin_token: str | None = Field(default=None, max_length=128)
    time_s: float = Field(ge=0.0, le=86400, allow_inf_nan=False)


class VideoStopInput(BaseModel):
    admin_token: str | None = Field(default=None, max_length=128)
    session_id: str = Field(min_length=1, max_length=64)


class PythonVideoStream:
    def __init__(self, *, recorder=None, incidents=None) -> None:
        self._incidents = IncidentCapture(incidents) if incidents is not None else None
        self._recorder = recorder
        self._lock = threading.RLock()
        self._cap = None
        self._detector = None
        self._display = DisplayWindow()
        self._points = PointTracker()
        self._source_kind = ''
        self._alarms = WaveAlarms()
        self._history = deque(maxlen=1500)
        self._sample_stream = None
        self._reset_live_clock()
        self._detecting = True
        self._calibration_pending = False
        self._calibration_since = None
        self._id: str | None = None
        self._fps = 0.0
        self._frame_count = 0
        self._next_index = 0
        self._duration = 0.0
        self._width = 0
        self._height = 0
        self._live_cv = threading.Condition(self._lock)
        self._live_thread: threading.Thread | None = None
        self._live_stop = False
        self._scope_view = None
        self._live_event = None
        self._live_packet: dict | None = None
        self._live_overlay_result: dict | None = None
        self._overlay_ms: int | None = None
        self._live_serial = 0
        self._live_served = 0
        self._live_error = ''

    def _close(self) -> None:
        self._alarms.reset()
        if self._incidents:
            self._incidents.reset()
        self._live_stop = True
        self._live_cv.notify_all()
        self._live_event = None
        self._live_packet = None
        self._display = DisplayWindow()
        self._live_overlay_result = None
        if self._cap is not None:
            self._cap.release()
        self._cap = None
        self._sample_stream = None
        self._detector = None
        self._detecting = False
        self._id = None
        self._history.clear()

    def close(self) -> None:
        with self._lock:
            self._close()

    def stop(self, session_id: str) -> None:
        """Stop only the specified session; stale UI requests cannot stop a new one."""
        with self._lock:
            self._verify(session_id)
            self._close()

    def set_detection(self, session_id: str, enabled: bool, *, actor=None) -> dict:
        """切换判定。文件首帧仅供预览，检测要从同一帧开始。"""
        with self._live_cv:
            self._verify(session_id)
            if enabled and not self._detecting:
                if self._detector.layout is None and not self._detector.settings.auto_calibrate:
                    raise InvalidFrame('请开发者先完成波形标定')
                # 预览已读过第 0 帧。重新送入首个采样区间，单帧录制也不能跳过。
                if self._source_kind == 'csv' and self._next_index == 1:
                    self._seek_capture(0)
                else:
                    self._history.clear()
                    self._detector.reset()
                    self._points = PointTracker()
                    if self._sample_stream:
                        self._sample_stream.reset()
                if self._incidents:
                    self._incidents.actor = actor
                self._calibration_pending = self._detector.settings.auto_calibrate
                self._calibration_since = None
            if self._source_kind == 'csv':
                self._cap.trace_enabled = enabled and 'multi_trace' in self._detector.plan.keys
            if self._detecting != enabled and self._source_kind in LIVE_WAVES:
                self._live_served = self._live_serial
                self._live_event = None
                self._detect_after = time.monotonic()
            self._detecting = enabled
            if not enabled:
                self._alarms.reset()
                self._display.protect_pending = False
                self._calibration_pending = False
                if self._incidents:
                    self._incidents.reset()
                self._live_overlay_result = None
                self._history.clear()
            return {'detecting': self._detecting}

    def _verify(self, sid: str) -> None:
        if sid != self._id or self._cap is None:
            raise SessionExpired('波形会话已结束，请重新打开')

    def open(self, req: WaveVideoOpenInput,
             source_settings: VideoSourceSettings | None = None,
             waveform_layout: WaveLayout | None = None,
             waveform_settings: WaveSettings | None = None, *, actor=None) -> dict:
        settings = source_settings or VideoSourceSettings()
        # 开发者可以先看导入的原始波形。真正启动检测时仍须有标定或启用自动对框。
        file_preview = settings.kind == 'csv' and not req.detecting
        if waveform_settings is None or (waveform_layout is None and not file_preview
                                         and not (req.detecting and waveform_settings.auto_calibrate)):
            raise InvalidFrame('请开发者先完成波形标定')
        if settings.kind in LIVE_WAVES:
            if req.start_time_s:
                raise InvalidFrame('实时采集只允许从当前时刻打开波形会话')
            # 先释放原设备再打开，避免两个采集进程争用 USB。
            with self._lock:
                self._close()
                cap = LiveWaveCapture(settings)
                if self._recorder is not None:
                    self._recorder.attach(cap.reader)
                return self._open_capture(req, settings, waveform_layout, waveform_settings, cap, actor)
        return self._open_capture(req, settings, waveform_layout, waveform_settings,
                                  open_capture(settings), actor)

    def _open_capture(self, req, settings, waveform_layout, waveform_settings, cap, actor=None):
        live = settings.kind in LIVE_WAVES
        try:
            width, height = cap.width, cap.height
            fps = cap.fps
            frame_count = 0 if live else cap.frame_count
            if waveform_layout and (height, width) != (waveform_layout.height, waveform_layout.width):
                raise VideoDimensionsMismatch(width, height, waveform_layout)
            detector = WaveformDetector(waveform_layout, waveform_settings)
            cap.trace_enabled = 'multi_trace' in detector.plan.keys and (req.detecting or settings.kind != 'csv')
            with self._lock:
                self._close()
                if self._incidents:
                    self._incidents.actor = actor
                self._cap = cap
                self._detector = detector
                self._points = PointTracker()
                check = detector.settings.raw_check
                if check.mode != 'off':
                    self._sample_stream = SampleStream(check)
                self._detecting = req.detecting
                self._calibration_pending = waveform_settings.auto_calibrate and (
                    req.detecting or waveform_layout is None)
                self._calibration_since = None
                self._id = 'wave-' + uuid4().hex
                self._width, self._height = width, height
                self._fps = fps
                self._frame_count = frame_count
                self._duration = getattr(cap, 'duration_s', frame_count / fps) if frame_count and not live else 0.0
                self._frame_count = frame_count if not live else 0
                self._source_kind = settings.kind
                self._reset_live_clock()
                self._detect_after = 0.
                self._live_stop = False
                self._live_error = ''
                self._live_serial = 0
                self._live_served = 0
                self._live_packet = self._live_overlay_result = None
                self._display = DisplayWindow(track=waveform_settings.auto_calibrate)
                self._history.clear()
                self._next_index = 0
                if not live:
                    self._seek_capture(req.start_time_s)
                self._scope_view = req.scope_view
                packet = self._next_locked()
                if packet['ended']:
                    raise InvalidFrame('波形源没有可用样点')
                if live:
                    self._live_packet = packet
                    self._live_serial = 1
                    self._live_served = 1
                    thread = threading.Thread(target=self._live_loop, args=(self._id,),
                                              name='ZeboVision-LiveCapture', daemon=True)
                    self._live_thread = thread
                    thread.start()
                return self._session_info() | {'frame': packet}
        except Exception:
            with self._lock:
                if self._cap is cap:
                    self._close()
                else:
                    cap.release()
            raise

    def _session_info(self) -> dict:
        return {'session_id': self._id, 'fps': self._fps,
                'width': self._width, 'height': self._height,
                'duration_s': self._duration, 'frame_count': self._frame_count,
                'stage_mode': 'waveform', 'source_kind': self._source_kind,
                'is_live': self._source_kind in LIVE_SOURCES,
                'detecting': self._detecting}

    def _seek_capture(self, time_s: float) -> None:
        if self._source_kind in LIVE_SOURCES:
            raise InvalidFrame('实时来源不支持进度条或时间跳转')
        assert self._cap is not None
        index = max(0, int(round(time_s * self._fps)))
        if self._frame_count:
            index = min(index, self._frame_count - 1)
        self._cap.seek(index)
        self._alarms.reset()
        self._display = DisplayWindow(track=self._detector.settings.auto_calibrate)
        self._points = PointTracker()
        if self._incidents:
            self._incidents.reset()
        self._next_index = index
        self._live_overlay_result = None
        self._detector.reset()
        if self._sample_stream:
            self._sample_stream.reset()
        self._history.clear()

    def seek(self, req: VideoSeekInput) -> dict:
        with self._lock:
            self._verify(req.session_id)
            self._seek_capture(req.time_s)
            self._scope_view = req.scope_view
            return self._next_locked()

    def next(self, req: VideoNextInput) -> dict:
        with self._live_cv:
            self._verify(req.session_id)
            self._scope_view = req.scope_view
            if self._source_kind in LIVE_SOURCES:
                deadline = time.monotonic() + 5.0
                while (self._live_serial <= self._live_served and not self._live_error
                       and time.monotonic() < deadline):
                    self._live_cv.wait(timeout=max(0.0, deadline - time.monotonic()))
                    self._verify(req.session_id)
                if self._live_error:
                    raise InvalidFrame(self._live_error)
                if self._live_packet is None or self._live_serial <= self._live_served:
                    raise InvalidFrame('等待实时画面超时，请检查数据源连接')
                now = time.monotonic()
                event = self._live_event
                self._live_event = None
                # 只暂存一帧。短时间内优先呈现 NG 首帧，暂停后直接恢复最新完整窗。
                if event:
                    serial, frame = event
                    if now - frame['display']['end'] <= .15 and not self._display.reset:
                        self._live_served = serial
                        return frame
                self._live_served = self._live_serial
                display = self._display.live(self._cap, now)
                if event:
                    display = self._display.keyframe(display, self._view_state())
                return dict(self._live_packet, display=display)
            return self._next_file_locked(req)

    def preview_recording(self, sid, after):
        with self._lock:
            self._verify(sid)
            if self._recorder is None or not isinstance(self._cap, LiveWaveCapture):
                raise ValueError('没有实时采集')
            return self._recorder.latest(self._cap.reader, after)

    def start_recording(self, sid, pre):
        with self._lock:
            self._verify(sid)
            if self._recorder is None or not isinstance(self._cap, LiveWaveCapture):
                raise InvalidFrame('仅实时波形会话可录制')
            return self._recorder.start(self._cap.reader, pre)

    def alarm_after(self, sid, serial):
        with self._lock:
            self._verify(sid)
            return self._alarms.after(serial)

    def acquisition_status(self, sid):
        with self._lock:
            self._verify(sid)
            if not isinstance(self._cap, LiveWaveCapture):
                raise InvalidFrame('当前来源不提供实时波形采集状态')
            result = self._live_packet['result']
            return {**result['acquisition'], **self._cap.reader.stats(), 'alarm_id': self._alarms.latest,
                    'frame_index': result['frame_index'], 'detecting': self._detecting,
                    'failed': bool(self._live_error)}

    def _next_file_locked(self, req: VideoNextInput) -> dict:
        if req.batch_frames == 1:
            return self._next_locked()
        packet = None
        intermediate = []
        total_decode_ms = 0.0
        total_analysis_ms = 0.0
        count = 0
        for _ in range(req.batch_frames):
            candidate = self._next_locked(with_preview=False)
            if candidate['ended']:
                break
            if packet is not None:
                sample = dict(packet['result'])
                sample['history'] = []  # Only current frame needs chart.
                intermediate.append(sample)
            packet = candidate
            cost = candidate['performance']
            total_decode_ms += cost['decode_ms']
            total_analysis_ms += cost['analysis_ms']
            count += 1
            # 合并回放帧时在异常首帧交付，不能用后续画面覆盖事件。
            if 'display' in candidate:
                break
        if packet is None:
            if self._incidents:
                self._incidents.reset()
            return {'ended': True}
        start_preview = time.perf_counter()
        if 'display' not in packet:
            packet['display'] = self._display.offline(self._cap)
            self._remember_display(packet)
        if candidate['ended'] and self._incidents:
            self._incidents.reset()
        packet['performance'] = {
            'frames': count,
            'decode_ms': round(total_decode_ms / count, 2),
            'analysis_ms': round(total_analysis_ms / count, 2),
            'preview_ms': round((time.perf_counter() - start_preview) * 1000, 2),
        }
        packet['samples'] = intermediate
        return packet

    def _live_loop(self, session_id: str | None) -> None:
        while True:
            with self._live_cv:
                if self._live_stop or self._id != session_id:
                    return
                cap = self._cap
            # 接收等待不能占用会话锁，停止、查询和切换来源可立即唤醒。
            try:
                delivery = cap.reader.take()
            except Exception:
                with self._live_cv:
                    if self._id == session_id:
                        if self._incidents:
                            self._incidents.reset()
                        self._live_error = '实时采集接收失败，请重新连接'
                        self._live_cv.notify_all()
                        cap.release()
                return
            with self._live_cv:
                if self._live_stop or self._id != session_id:
                    return
                try:
                    chunk, stats = delivery
                    if chunk and chunk.received < self._detect_after:
                        continue
                    cap.accept(chunk, stats)
                    packet = self._next_locked(with_preview=False, received=True)
                except Exception:
                    if self._incidents:
                        self._incidents.reset()
                    self._live_error = '实时波形处理失败，请检查采集源并重新连接'
                    self._live_cv.notify_all()
                    cap.release()
                    return
                self._live_packet = packet
                self._live_serial += 1
                if 'display' in packet:
                    self._live_event = (self._live_serial, packet)
                elif self._display.reset:
                    self._live_event = None
                self._live_cv.notify_all()

    def snapshot_raw(self, source: VideoSourceSettings, profile, previous=None):
        with self._lock:
            if self._source_kind == source.kind and self._cap is not None:
                if self._cap.previous is None or self._live_error:
                    raise InvalidFrame('没有可用实时采样')
                if source.kind != 'hantek':
                    return calibration_snapshot(self._cap, profile, previous)
                # 锁内只复制触发块引用。拼接、投影和编码时采集与判定照常推进。
                cap = copy(self._cap)
                cap.window = copy(cap.window)
                cap.calibration_chunks = tuple(cap.calibration_chunks)
            else:
                return self._snapshot_once(source, profile, previous)
        return calibration_snapshot(cap, profile, previous)

    @staticmethod
    def _snapshot_once(source, profile, previous):
        cap = LiveWaveCapture(source)
        try:
            cap.trace_enabled = False
            until = time.monotonic() + (9 if cap.reader.hardware else source.raw_window_s+2)
            first = None
            while time.monotonic() < until:
                cap.read()
                if cap.previous is not None and cap.quality in ('', 'ACQUISITION_CONTINUITY_UNVERIFIED'):
                    if cap.reader.hardware:
                        if first is None or cap.previous.received < first:
                            first = cap.previous.received
                        if cap.previous.received-first < source.capture_window_ms / 1000 and time.monotonic() < until-.5:
                            continue
                    return calibration_snapshot(cap, profile, previous)
            raise InvalidFrame('实时标定等待采样超时')
        finally:
            cap.release()

    def align(self, session_id: str) -> dict:
        """使用当前门控窗口当场对框，暂停回放时也无需读取下一帧。"""
        with self._lock:
            self._verify(session_id)
            cap = self._cap
            if self._detector.settings.raw_check.mode != 'decide':
                raise InvalidFrame('请在原始波形判定模式使用手动对框')
            valid = cap.summary and cap.quality in ('', 'ACQUISITION_CONTINUITY_UNVERIFIED')
            fit = cap.pipeline.points.fit(cap.source, cap.pipeline.projection) if valid else None
            if fit is None:
                raise InvalidFrame('未找到完整波形和基线，已保留原框')
            self._calibrate_once(fit)
            self._display.enable_tracking()
            self._points.last = fit.layout
            self._points.updated = self._point_time()
            result = dict(active_geometry(fit.layout), tracked_bounds=[fit.top, fit.base])
            self._layout_projection(result)
            if self._live_packet and not self._live_packet.get('ended'):
                self._live_packet = dict(self._live_packet, result={**self._live_packet['result'], **result})
            return result

    def _point_time(self):
        if isinstance(self._cap, LiveWaveCapture):
            return self._cap.previous.received if self._cap.previous is not None else None
        return self._next_index / self._fps

    def _layout_projection(self, result):
        if result.get('active_layout') and self._cap.pipeline and self._cap.pipeline.projection:
            result['active_layout'] = dict(result['active_layout'], projection=list(self._cap.pipeline.projection))

    def _point_geometry(self, summary, realtime, blocking):
        cfg = self._detector.settings
        if cfg.raw_check.mode != 'decide':
            return None
        if not cfg.track_points:
            return None, None
        if blocking and blocking != 'ACQUISITION_FILLING':
            self._points = PointTracker()
            self._calibration_since = None
        cap = self._cap
        valid = summary and not blocking
        pipe = cap.pipeline
        fit = pipe.points.fit(cap.source, pipe.projection) if valid else None
        if self._calibration_pending and valid:
            # 硬件按首个有效块开始计时，设备打开或断流等待时间不能充当采样时间。
            ready = True
            if realtime and cap.reader.hardware:
                if self._calibration_since is None:
                    self._calibration_since = cap.previous.received
                ready = cap.previous.received - self._calibration_since >= cap.source.raw_window_s
            if ready and fit is not None:
                self._calibrate_once(fit)
            elif fit and fit.projection != pipe.projection:
                fit = None
        elif fit and fit.projection != pipe.projection:
            # 只有视野越界才重投影。不得把本窗基线下移当成新的正常高度。
            anchored = fit
            if self._detector.layout and cfg.height_anchor:
                anchored = preserve_guard(fit, self._detector.layout, cfg.height_anchor,
                                          pipe.projection or bounds_of(cap.source))
            if anchored is None:
                fit = None
            else:
                self._calibrate_once(anchored)
        layout = self._detector.layout
        if layout is None:
            return None, None
        bounds, tracked = self._points.follow(fit, layout, self._detector.settings, self._point_time())
        return bounds, tracked or layout

    def _calibrate_once(self, fit):
        # 只替换会话内的几何和锚点。旧框的轮廓参考不能套在新框上，也不从未知波形学习。
        layout = fit.layout
        cfg = replace(self._detector.settings, track_points=True, height_anchor=(fit.top, fit.base),
                      center_anchor=layout.center_x, role_reference=(), entropy_ranges=(),
                      width_anchor=(layout.outer_half_width, layout.inner_half_width, layout.top_half_width))
        self._cap.pipeline.set_projection(fit.projection)
        self._detector.realign(layout, cfg)
        self._points = PointTracker()
        self._calibration_pending = False
        self._live_overlay_result = None

    def _reset_live_clock(self) -> None:
        # 会话起点与解码完成时刻使用同一个高精度时钟。采集接收、超时仍用 monotonic。
        self._live_started = self._last_live_tick = time.perf_counter()
        self._last_live_time = -1.0

    def _live_frame_time(self, tick: float) -> float:
        if tick < self._last_live_tick:
            raise InvalidFrame('实时会话时钟回退')
        elapsed = tick - self._live_started
        # Windows 上同一时钟刻度可能处理多帧。只移动到下一个可表示的秒值，
        # 不按帧率虚增报警时长；下一刻度仍相对原始会话起点计时。
        if elapsed <= self._last_live_time:
            elapsed = math.nextafter(self._last_live_time, math.inf)
        self._last_live_tick = tick
        self._last_live_time = elapsed
        return elapsed

    def _view_state(self):
        return self._scope_view.model_dump(mode='json', exclude_none=True) if self._scope_view else None

    def _remember_display(self, packet):
        capture = self._incidents
        if not (capture and self._detecting and capture.store.enabled and capture.store.worker):
            return
        result = packet['result']
        t = packet['time_s']
        display = packet.get('display')
        try:
            if isinstance(self._cap, LiveWaveCapture):
                if self._cap.quality not in ('', 'ACQUISITION_FILLING', 'ACQUISITION_CONTINUITY_UNVERIFIED'):
                    return
                if not display and self._cap.previous is not None and capture.replay.due(t):
                    display = self._display.live(self._cap, time.monotonic(), preview_only=True)
            if not display:
                return
            uid = capture.replay_uid if display.get('capture') else None
            if not display.get('capture'):
                display = self._display.keyframe(display, self._view_state())
            layout = self._detector.layout
            fallback = asdict(layout) if layout and not result.get('active_layout') else None
            capture.replay.add(t, result, display, fallback, uid)
        except Exception:
            capture.store.failure()
            capture.replay.reset()

    def _next_locked(self, with_preview: bool = True, *, received=False) -> dict:
        started = time.perf_counter()
        cap = self._cap
        frame = None
        if isinstance(cap, LiveWaveCapture):
            if not received:
                cap.read()
            self._display.ingest(cap)
        elif not cap.advance():
            if self._incidents and with_preview:
                self._incidents.reset()
            return {'ended': True}
        decoded_at = time.perf_counter()
        index = self._next_index
        self._next_index += 1
        t = self._live_frame_time(decoded_at) if self._source_kind in LIVE_WAVES else index/self._fps
        data = None
        summary = getattr(self._cap, 'summary', None)
        realtime = isinstance(self._cap, LiveWaveCapture)
        quality = cap.quality
        sample_stream = self._sample_stream
        # 独立触发限制结论的覆盖范围，不否决已经采到的观测窗。
        blocking = quality if quality != 'ACQUISITION_CONTINUITY_UNVERIFIED' else ''
        # 原始主判定逐触发消费。硬件可能每秒上百次触发，只有画面观察量按 30 Hz 刷新。
        # PointWindow 仍收集每块的门控点和峰值，过短的显示窗口按半窗刷新。
        if (realtime and cap.reader.hardware and self._detecting and not blocking and summary
                and sample_stream and sample_stream.cfg.mode == 'decide'):
            now = cap.previous.host_ms
            if (self._live_overlay_result is not None and self._overlay_ms is not None
                    and 0 < now - self._overlay_ms < min(1000 / 30, cap.source.raw_window_s * 500)):
                summary['geometry_updated'] = False
            else:
                self._overlay_ms = now
        else:
            self._overlay_ms = None
        reuse = (summary and not summary['geometry_updated'] and self._live_overlay_result is not None)
        point_geometry = None if reuse and realtime else self._point_geometry(summary, realtime, blocking)
        if blocking:
            if sample_stream and blocking != 'ACQUISITION_FILLING':
                sample_stream.reset()
            self._detector.reset()
            self._history.clear()
        if self._detecting:
            assert isinstance(self._detector, WaveformDetector)
            # 最后一个完整形态窗可以继续展示，但不能再次推进报警时长和学习历史。
            if reuse:
                data = dict(self._live_overlay_result, time_s=t)
            else:
                try:
                    if summary:
                        # 连续模拟流按已采样时长累计，消费线程积压不能延长报警计时。
                        sample_t = t
                        if realtime and not self._cap.reader.hardware:
                            sample_t = (summary['start_index']+summary['samples'])/self._cap.pipeline.rate
                        data = self._detector.process(frame, sample_t, trace_mask=self._cap.pipeline.trace,
                                                      signal=summary, point_geometry=point_geometry)
                        data['time_s'] = t
                        summary['geometry_updated'] = True
                    else:
                        data = self._detector.process(None, t, trace_mask=cap.empty_mask,
                                                      point_geometry=point_geometry)
                except ValueError as exc:
                    raise InvalidFrame(str(exc)) from exc
                self._history.append({'time_s': t, 'entropy': data['entropy'],
                                      'symmetry': data['symmetry']})
                while self._history and self._history[0]['time_s'] < t - 5.0:
                    self._history.popleft()
            if summary:
                data['signal'] = summary
                if sample_stream and blocking in ('', 'ACQUISITION_FILLING'):
                    sample_stream.apply(data, cap.pipeline, summary, realtime)
            if blocking:
                data.update(status='UNKNOWN', reason=blocking,
                            triggered_algorithms=[], abnormal_run_s=0.0)
                self._detector.reset()
        self._live_overlay_result = None if blocking else data
        result = dict(data) if data is not None else self._detector.empty_result(t)
        if self._detecting:
            self._display.observe_result(result)
        # 单纯预览也使用同一定位逻辑，不启动判定、计时或学习。
        if not self._detecting and point_geometry is not None:
            bounds, tracked = point_geometry
            result.update(active_geometry(tracked), tracked_bounds=list(bounds) if bounds else None)
        elif not self._detecting and summary and self._detector.settings.height_anchor:
            _, tracked = align_trace(self._detector.layout, self._detector.settings.height_anchor,
                                     cap.pipeline.trace)
            result.update(active_geometry(tracked))
        self._layout_projection(result)
        result.update(session_id=self._id, frame_index=index,
                      continuity_unverified=cap.continuity_unverified,
                      history_ready=result['status'] not in ('WARMUP', 'UNKNOWN', 'PAUSED'),
                      history=list(self._history))
        analyzed = time.perf_counter()
        packet = {'ended': False, 'frame_index': index, 'time_s': t,
                  'result': result, 'detecting': self._detecting,
                  'performance': {'frames': 1,
                                  'decode_ms': round((decoded_at-started)*1000, 2),
                                  'analysis_ms': round((analyzed-decoded_at)*1000, 2),
                                  'preview_ms': 0.0}}
        if realtime:
            latest = self._cap.previous
            result['acquisition'] = dict(self._cap.health, quality=quality,
                analyzed_ms=round((time.monotonic()-self._cap.started)*1000, 2),
                processing_ms=round((time.monotonic()-latest.received)*1000, 2) if latest else None)
        if self._detecting:
            def freeze():
                if 'display' in packet:
                    return packet['display']
                if realtime:
                    # 按触发块的接收时刻定格。晚于显示窗完成的判定仍要保留本块波形。
                    end = latest.received if latest is not None else time.monotonic()
                    delta = self._display.live(cap, end)
                else:
                    delta = self._display.offline(cap)
                packet['display'] = self._display.keyframe(delta, self._view_state())
                return packet['display']

            self._alarms.observe(result, self._detector.layout, realtime, freeze)
            if self._alarms.latest:
                packet['alarm_id'] = self._alarms.latest
        if self._incidents and self._detecting:
            self._incidents.observe(self._source_kind, cap, self._detector, result, realtime,
                                    freeze=freeze, incident_id=self._alarms.incident_id)
            result['archive_failed'] = self._incidents.store.failed
            result['archive_disabled'] = not self._incidents.store.enabled
        if with_preview and 'display' not in packet:
            packet['display'] = (self._display.live(self._cap, time.monotonic()) if realtime
                                 else self._display.offline(self._cap))
            packet['performance']['preview_ms'] = round((time.perf_counter()-analyzed)*1000, 2)
        self._remember_display(packet)
        return packet
