"""兼容原客户端路由名称，只接受采样数据源。"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from zhuru_wave_backend.services.calibration_view import Bounds, bounds_of, calibration_snapshot, projected_source
from zhuru_wave_backend.services.wave_errors import InvalidFrame, SessionExpired
from zhuru_wave_backend.services.user_access import AccessDenied
from zhuru_wave_backend.services.video_stream import (
    VideoNextInput, VideoSeekInput, VideoStopInput,
)
from zhuru_wave_backend.services.video_source import VideoSourceSettings, open_capture, LIVE_SOURCES, LIVE_WAVES

router = APIRouter(prefix='/api/video')

def stream_for(request, req, action='read'):
    if not req.session_id.startswith('wave-'):
        raise HTTPException(409, '波形会话已失效')
    access = request.app.state.user_access
    if action == 'admin' or (action == 'detect' and req.admin_token):
        try:
            access.require_admin(req.admin_token)
        except AccessDenied as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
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


@router.post('/align')
def align(req: VideoStopInput, request: Request) -> dict:
    try:
        return stream_for(request, req, 'detect').align(req.session_id)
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
    except InvalidFrame as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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


class VideoSourceConfigInput(VideoSourceAdminInput):
    include_profiles: bool = False


class VideoSnapshotInput(VideoSourceAdminInput):
    previous_bounds: Bounds | None = None
    time_s: float = Field(default=0.0, ge=0.0, le=86400, allow_inf_nan=False)


class RecordingInfoInput(VideoSourceAdminInput):
    path: str = Field(min_length=1, max_length=4096)
    part: str | None = Field(default=None, max_length=64)
    manual_channels: bool = False


class SaveVideoSourceInput(VideoSourceAdminInput):
    source: VideoSourceSettings
    keep_import: bool = False
    csv_text: str | None = Field(default=None, max_length=12_000_000)
    recording_part: str | None = Field(default=None, max_length=64)
    manual_channels: bool = False
    # 兼容字段名：管理员选中的 CSV、原生 .zwraw 或 metadata.json 绝对路径。
    csv_path: str | None = Field(default=None, min_length=1, max_length=4096)


@router.get('/source')
def public_video_source(request: Request) -> dict:
    return request.app.state.video_source.public()


@router.post('/source/config')
def admin_video_source(req: VideoSourceConfigInput, request: Request) -> dict:
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        store = request.app.state.video_source
        return store.editor() if req.include_profiles else store.current().model_dump()
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc


@router.post('/source/recording-info')
def recording_info(req: RecordingInfoInput, request: Request) -> dict:
    from zhuru_wave_backend.services.recording_metadata import inspect_recording
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        from zhuru_wave_backend.services.recording_bundle import recording_path
        with recording_path(req.path) as path:
            _, info = inspect_recording(path, req.part, manual=req.manual_channels)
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
                            manual_channels=req.manual_channels, keep_import=req.keep_import)
        # 换坐标、窗口、通道或输入类型后，旧熵值参考不再可比；七个框仍保留。
        axes = ('kind', 'scan_min', 'scan_max', 'beam_min', 'beam_max',
                'scan_channel', 'beam_channel', 'ttlb_channel')
        keys = (*axes, 'raw_window_s', 'raw_collector', 'demo_sample_rate',
                'device_rate', 'device_block_size', 'device_ranges')
        invalidated = (before.kind in ('demo', 'csv', *LIVE_WAVES) or result.kind in ('demo', 'csv', *LIVE_WAVES)) and any(
            getattr(before, k) != getattr(result, k) for k in keys)
        if invalidated:
            from dataclasses import replace
            profile = request.app.state.waveform_profile.current()
            request.app.state.waveform_profile.save(profile.model_copy(update={
                'calibration_bounds': (None if any(getattr(before, k) != getattr(result, k) for k in axes)
                                       else profile.calibration_bounds),
                'settings': replace(profile.settings, entropy_ranges=(), role_reference=())}))
        request.app.state.wave_stream.close()
        store.cleanup_previous(before.raw_id)
        return {'source': result.model_dump(), 'reference_invalidated': invalidated}
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/snapshot')
def waveform_snapshot(req: VideoSnapshotInput, request: Request) -> dict:
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        source = request.app.state.video_source.current()
        duration_s = time_s = 0.
        profile = request.app.state.waveform_profile.current()
        source = projected_source(source, profile.calibration_bounds)
        if source.kind in LIVE_WAVES:
            proposal, display = request.app.state.wave_stream.snapshot_raw(source, profile, req.previous_bounds)
        else:
            cap = open_capture(source)
            try:
                cap.trace_enabled = False
                duration_s = cap.duration_s
                cap.seek(min(cap.frame_count - 1, round(req.time_s * cap.fps)))
                time_s = cap.index / cap.fps
                if not cap.advance():
                    raise InvalidFrame('所选区间没有样点')
                proposal, display = calibration_snapshot(cap, profile, req.previous_bounds)
            finally:
                cap.release()
        return dict(width=640, height=480, auto_calibration=proposal, original_bounds=bounds_of(source),
                    duration_s=duration_s, time_s=time_s, display=display)
    except AccessDenied as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from exc
    except (InvalidFrame, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
