"""开发者录制与复核接口。文件名由后端生成，数据根目录经主进程选择。"""

from base64 import b64encode
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from zhuru_wave_backend.services.scope_render import render
from zhuru_wave_backend.services.user_access import AccessDenied
from zhuru_wave_backend.services.wave_errors import SessionExpired

router = APIRouter(prefix='/api/recordings')
Channel = Literal['X1', 'Y1', 'X2', 'Y2']


class Developer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    admin_token: str = Field(min_length=1, max_length=128)


class StorageChoice(Developer):
    directory: str | None = Field(min_length=1, max_length=4096)


class Start(Developer):
    session_id: str = Field(min_length=1, max_length=64)
    pre: bool = True


class Preview(Developer):
    session_id: str = Field(min_length=1, max_length=64)
    after: int = Field(default=0, ge=0, lt=2**53)


class Stop(Developer):
    id: str = Field(pattern='^[a-f0-9]{32}$')


class Open(Developer):
    physical: bool = False
    id: str | None = Field(default=None, pattern='^[a-f0-9]{32}$')
    selected: str | None = Field(default=None, min_length=1, max_length=4096)


class Interval(Developer):
    handle: str = Field(pattern='^[a-f0-9]{32}$')
    start: int = Field(ge=0, lt=2**53)
    count: int = Field(ge=1, le=1_000_000)


class View(Interval):
    recorded_scale: bool = False
    count: int = Field(ge=1, le=25_000_000)
    cursor: str | None = Field(default=None, pattern='^[a-f0-9]{32}$')
    mode: Literal['split', 'overlay', 'xy', 'crt', 'monitor']
    channels: list[Channel] = Field(default_factory=list, max_length=4)
    x: Channel = 'X1'
    y: Channel = 'Y1'
    ttl: Literal['', 'X1', 'Y1', 'X2', 'Y2'] = ''


@contextmanager
def authorized(req, request, *, heavy=False):
    app = request.app.state
    try:
        app.user_access.require_admin(req.admin_token)
        if heavy and not app.playback.slots.acquire(blocking=False):
            raise HTTPException(429, '回放任务繁忙')
        try:
            yield app
        finally:
            if heavy:
                app.playback.slots.release()
    except AccessDenied as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from exc
    except SessionExpired as exc:
        raise HTTPException(409, '实时会话已变化') from exc
    except (ValueError, OSError, TypeError, OverflowError, KeyError) as exc:
        # 不把绝对路径、输入值或原始异常带到 IPC 日志。
        raise HTTPException(422, '请检查实时会话、录制完整性、通道和样点区间') from exc


@router.post('/storage')
def storage(req: Developer, request: Request):
    with authorized(req, request) as app:
        return app.wave_storage.info()


@router.post('/storage/save')
def save_storage(req: StorageChoice, request: Request):
    with authorized(req, request) as app:
        try:
            return app.wave_storage.select(req.directory)
        except (ValueError, OSError, RuntimeError):
            raise HTTPException(422, '数据文件夹不可用，请选择可写入的目录') from None


@router.post('/preview')
def preview(req: Preview, request: Request):
    with authorized(req, request) as app:
        result = app.wave_stream.preview_recording(req.session_id, req.after)
        if result and 'values' in result:
            # 在采集和会话锁外编码，保留物理通道顺序、原始 float32 及触发边界。
            result['values'] = b64encode(result['values'].astype('<f4', copy=False).tobytes()).decode('ascii')
        return result


@router.post('/start')
def start(req: Start, request: Request):
    with authorized(req, request) as app:
        return app.wave_stream.start_recording(req.session_id, req.pre)


@router.post('/stop')
def stop(req: Stop, request: Request):
    with authorized(req, request) as app:
        return app.recorder.stop(req.id)


@router.post('/status')
def status(req: Developer, request: Request):
    with authorized(req, request) as app:
        return app.recorder.status()


@router.post('/list')
def catalog(req: Developer, request: Request):
    with authorized(req, request, heavy=True) as app:
        state = app.recorder.status()
        current = state['id'] if state['state'] in ('recording', 'stopping') else ''
        return app.playback.catalog(current)


@router.post('/open')
def open_recording(req: Open, request: Request):
    with authorized(req, request, heavy=True) as app:
        return app.playback.open(req.id, req.selected, physical=req.physical)


@router.post('/view')
def view(req: View, request: Request):
    with authorized(req, request, heavy=True) as app:
        if req.mode == 'monitor':
            return app.playback.monitor(req)
        if req.count > 250_000:
            raise ValueError('回放区间无效')
        bounds = app.playback.display_bounds(req.handle, req.x, req.y) if req.recorded_scale else None
        window = app.playback.read(req.handle, req.start, req.count, xy=req.mode in ('xy', 'crt'))
        return render(window, req, bounds=bounds)


@router.post('/export')
def export(req: Interval, request: Request):
    with authorized(req, request, heavy=True) as app:
        return app.playback.export(req.handle, req.start, req.count)
