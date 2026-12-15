"""Python-owned local-video decoding and synchronized annotated frames."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
import base64
import math
import cv2

from sample_backend.services.waveform_alignment import suggest_calibration
from sample_backend.services.waveform_detection import extract_trace
from sample_backend.services.water_session import InvalidFrame, SessionExpired
from sample_backend.services.user_access import AccessDenied
from sample_backend.services.video_stream import (
    VideoOpenInput, VideoNextInput, VideoSeekInput, VideoStopInput,
    VideoDimensionsMismatch, VideoDimensionsTooLarge,
)
from sample_backend.services.video_source import VideoSourceSettings, open_capture, LIVE_SOURCES, LIVE_WAVES

router = APIRouter(prefix='/api/video')


@router.post('/open')
def video_open(req: VideoOpenInput, request: Request) -> dict:
    try:
        settings = request.app.state.user_access.resolve_detector(req.detector, req.admin_token)
        source = request.app.state.video_source.current()
        return request.app.state.video_stream.open(req.model_copy(update={'detector': settings}), source)
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except VideoDimensionsMismatch as exc:
        raise HTTPException(status_code=422, detail={
            'code': 'CALIBRATION_RESOLUTION_MISMATCH',
            'video_width': exc.width, 'video_height': exc.height,
            'calibration_width': exc.calibration_width,
            'calibration_height': exc.calibration_height,
        }) from exc
    except VideoDimensionsTooLarge as exc:
        raise HTTPException(status_code=422, detail={
            'code': 'VIDEO_RESOLUTION_TOO_LARGE',
            'video_width': exc.width, 'video_height': exc.height,
        }) from exc
    except (ValueError, InvalidFrame) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def stream_for(request, req, action='read'):
    # 波形会话独占检测器。切换旧工位与旧视频不会释放波形会话。
    if not req.session_id.startswith('wave-'):
        return request.app.state.video_stream
    access = request.app.state.user_access
    if action == 'admin' or (action == 'detect' and req.admin_token):
        try:
            access.require_admin(req.admin_token)
        except AccessDenied as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
    if action == 'detect' and access.role == 'supervisor':
        raise HTTPException(403, 'READ_ONLY')
    return request.app.state.wave_stream


@router.post('/next')
def video_next(req: VideoNextInput, request: Request) -> dict:
    try:
        return stream_for(request, req, 'read').next(req)
    except SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidFrame as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/seek')
def video_seek(req: VideoSeekInput, request: Request) -> dict:
    try:
        return stream_for(request, req, 'admin').seek(req)
    except SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidFrame as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/detection/start')
def start_detection(req: VideoStopInput, request: Request) -> dict:
    try:
        return stream_for(request, req, 'detect').set_detection(req.session_id, True, actor=request.state.actor)
    except SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post('/detection/stop')
def stop_detection(req: VideoStopInput, request: Request) -> dict:
    try:
        return stream_for(request, req, 'detect').set_detection(req.session_id, False)
    except SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post('/stop')
def video_stop(req: VideoStopInput, request: Request) -> dict:
    try:
        stream_for(request, req, 'admin').stop(req.session_id)
        return {'stopped': True}
    except SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class VideoSourceAdminInput(BaseModel):
    admin_token: str = Field(min_length=1, max_length=128)


class VideoSnapshotInput(VideoSourceAdminInput):
    time_s: float = Field(default=0.0, ge=0.0, le=86400, allow_inf_nan=False)


class RecordingInfoInput(VideoSourceAdminInput):
    path: str = Field(min_length=1, max_length=4096)
    part: str | None = Field(default=None, max_length=64)
    manual_channels: bool = False


class SaveVideoSourceInput(VideoSourceAdminInput):
    source: VideoSourceSettings
    csv_text: str | None = Field(default=None, max_length=12_000_000)
    recording_part: str | None = Field(default=None, max_length=64)
    manual_channels: bool = False
    # 兼容字段名：管理员选中的 CSV、原生 .zwraw 或 metadata.json 绝对路径。
    csv_path: str | None = Field(default=None, min_length=1, max_length=4096)


@router.get('/source')
def public_video_source(request: Request) -> dict:
    return request.app.state.video_source.public()


@router.post('/source/config')
def admin_video_source(req: VideoSourceAdminInput, request: Request) -> dict:
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        return request.app.state.video_source.current().model_dump()
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc


@router.post('/source/recording-info')
def recording_info(req: RecordingInfoInput, request: Request) -> dict:
    from sample_backend.services.recording_metadata import inspect_recording
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        _, info = inspect_recording(req.path, req.part, manual=req.manual_channels)
        return info
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=422, detail='无法读取录制元数据') from exc


@router.post('/source/save')
def save_video_source(req: SaveVideoSourceInput, request: Request) -> dict:
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        store = request.app.state.video_source
        before = store.current()
        result = store.save(req.source, req.csv_text, req.csv_path, recording_part=req.recording_part,
                            manual_channels=req.manual_channels)
        # 换坐标、窗口、通道或输入类型后，旧熵值参考不再可比；七个框仍保留。
        keys = ('kind', 'raw_window_s', 'scan_min', 'scan_max', 'beam_min', 'beam_max',
                'scan_channel', 'beam_channel', 'ttlb_channel', 'raw_collector', 'demo_sample_rate', 'device_rate', 'device_ranges')
        invalidated = (before.kind in ('demo', 'csv', *LIVE_WAVES) or result.kind in ('demo', 'csv', *LIVE_WAVES)) and any(
            getattr(before, k) != getattr(result, k) for k in keys)
        if invalidated:
            from dataclasses import replace
            profile = request.app.state.waveform_profile.current()
            request.app.state.waveform_profile.save(profile.model_copy(update={
                'settings': replace(profile.settings, entropy_ranges=(), role_reference=())}))
        request.app.state.wave_stream.close()
        request.app.state.video_stream.close()
        store.cleanup_previous(before.raw_id)
        return {'source': result.model_dump(), 'reference_invalidated': invalidated}
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/snapshot')
def camera_snapshot(req: VideoSnapshotInput, request: Request) -> dict:
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        source = request.app.state.video_source.current()
        trace = None
        duration_s = 0.0
        time_s = 0.0
        if source.kind not in LIVE_SOURCES:
            cap = open_capture(source)
            try:
                if hasattr(cap, 'trace_enabled'):
                    cap.trace_enabled = False  # 标定快照只读取画面和轨迹。
                fps = float(cap.get(cv2.CAP_PROP_FPS))
                frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                if not math.isfinite(fps) or fps <= 0 or frames <= 0:
                    raise InvalidFrame('视频时长或帧率不可读取')
                duration_s = getattr(cap, 'duration_s', frames / fps)
                frame_index = min(frames - 1, max(0, round(req.time_s * fps)))
                if not cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index) and frame_index:
                    raise InvalidFrame('无法定位视频帧')
                ok, frame = cap.read()
                if not ok or frame is None:
                    raise InvalidFrame('所选视频帧不可读取')
                time_s = frame_index / fps
                if hasattr(cap, "pipeline"):
                    trace = cap.pipeline.trace
            finally:
                cap.release()
        else:
            frame = request.app.state.wave_stream.snapshot_raw(source)
        height, width = frame.shape[:2]
        if width * height > 4_194_304 or width < 1 or height < 1:
            raise InvalidFrame('摄像头分辨率超过支持范围')
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise InvalidFrame('摄像头画面编码失败')
        settings = request.app.state.waveform_profile.current().settings
        suggestion = (suggest_calibration(trace if trace is not None else extract_trace(frame, settings))
                      if max(width, height) <= 4096 else None)
        return {'width': width, 'height': height, 'auto_calibration': suggestion,
                'duration_s': duration_s, 'time_s': time_s,
                'jpeg_base64': base64.b64encode(encoded).decode('ascii')}
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except (InvalidFrame, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
