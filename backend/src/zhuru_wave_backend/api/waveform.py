"""七区标定、检测参数和数值波形会话。"""
import zipfile

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from zhuru_wave_backend.services.user_access import AccessDenied
from zhuru_wave_backend.services.calibration_view import projected_source
from zhuru_wave_backend.services.video_stream import (
    WaveVideoOpenInput, VideoDimensionsMismatch,
)
from zhuru_wave_backend.services.waveform_profile import WaveProfile, export_wave_profile, read_wave_profile

router = APIRouter(prefix='/api/waveform')


class SaveProfile(BaseModel):
    admin_token: str = Field(min_length=1, max_length=128)
    profile: WaveProfile


class ArchiveInput(BaseModel):
    admin_token: str = Field(min_length=1, max_length=128)
    file_path: str = Field(min_length=1, max_length=4096)


@router.get('/profile')
def get_profile(request: Request):
    return request.app.state.waveform_profile.current()


@router.get('/profile/defaults')
def get_defaults():
    # 只读出厂预设；应用仍走原管理员保存来源、保存标定接口。
    from zhuru_wave_backend.services.waveform_defaults import simulation_defaults
    return simulation_defaults()


@router.post('/profile/save')
def save_profile(req: SaveProfile, request: Request):
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        result = request.app.state.waveform_profile.save(req.profile)
        request.app.state.wave_stream.close()
        return result
    except AccessDenied as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(422, detail='波形配置保存失败') from exc


@router.post('/open')
def open_wave_video(req: WaveVideoOpenInput, request: Request):
    try:
        if req.admin_token or not req.detecting or req.start_time_s != 0:
            request.app.state.user_access.require_admin(req.admin_token)
        profile = request.app.state.waveform_profile.current()
        if profile.layout is None and not (req.detecting and profile.settings.auto_calibrate):
            raise HTTPException(422, detail='请开发者先完成七区域标定')
        if req.detecting:
            request.state.action = '开启检测'
        source = projected_source(request.app.state.video_source.current(), profile.calibration_bounds)
        return request.app.state.wave_stream.open(
            req, source, profile.layout, profile.settings, actor=request.state.actor)
    except AccessDenied as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from exc
    except VideoDimensionsMismatch as exc:
        raise HTTPException(422, detail={
            'code': 'CALIBRATION_RESOLUTION_MISMATCH',
            'video_width': exc.width, 'video_height': exc.height,
            'calibration_width': exc.calibration_width, 'calibration_height': exc.calibration_height,
        }) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post('/archive/export')
def archive_export(req: ArchiveInput, request: Request):
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        export_wave_profile(request.app.state.waveform_profile.current(), req.file_path)
        return {'saved': True}
    except AccessDenied as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(422, detail='波形配置导出失败') from exc


@router.post('/archive/import')
def archive_import(req: ArchiveInput, request: Request):
    try:
        request.app.state.user_access.require_admin(req.admin_token)
        profile = read_wave_profile(req.file_path)
        result = request.app.state.waveform_profile.save(profile)
        request.app.state.wave_stream.close()
        return result
    except AccessDenied as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from exc
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        raise HTTPException(422, detail='波形配置导入失败，原配置未替换') from exc


@router.get('/algorithms')
def algorithms():
    from zhuru_wave_backend.services.waveform_algorithms import BUILTINS
    return [{'key': a.key, 'title': a.title, 'default': a.default,
             'requires': list(a.requires), 'decision_allowed': a.decision_allowed} for a in BUILTINS]


class AcquisitionQuery(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


@router.post('/acquisition/status')
def acquisition_status(req: AcquisitionQuery, request: Request):
    from zhuru_wave_backend.services.wave_errors import SessionExpired
    try:
        return request.app.state.wave_stream.acquisition_status(req.session_id)
    except SessionExpired as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


class AlarmQuery(AcquisitionQuery):
    after: int = Field(default=0, ge=0, strict=True)


@router.post('/alarm')
def alarm(req: AlarmQuery, request: Request):
    from zhuru_wave_backend.services.wave_errors import SessionExpired
    try:
        return request.app.state.wave_stream.alarm_after(req.session_id, req.after)
    except SessionExpired as exc:
        raise HTTPException(409, detail=str(exc)) from exc
