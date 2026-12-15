"""FastAPI 应用工厂：装配中间件、路由和生命周期资源。"""

import hmac
import os
import sqlite3
from starlette.concurrency import run_in_threadpool
from .services.operation_audit import ACTIONS, OperationAudit
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from loguru import logger

from .api.control import router as control_router
from .api.detection import router as detection_router
from .api.video import router as video_router
from .api.waveform import router as waveform_router
from .api.incidents import router as incidents_router
from .services.incident_store import IncidentStore
from .api.recordings import router as recordings_router
from .services.recording_hub import RecordingHub
from .services.playback import PlaybackLibrary
from .api.raw_signal import router as raw_signal_router
from .api.users import router as users_router
from .api.stations import router as stations_router
from .api.routes import router as api_router
from .api.websocket import router as websocket_router
from .core.config import data_directory, session_token
from .core.logging import configure_logging
from .services.demo_jobs import DemoJobs
from .services.water_session import WaterDetectionSession
from .services.video_stream import PythonVideoStream
from .services.user_access import LocalUserAccess, AccessDenied
from .services.station_position import StageProfileStore
from .services.video_source import VideoSourceStore
from .services.waveform_profile import WaveProfileStore
from .services.event_hub import EventHub
from .services.raw_signal_session import RawSignalSession


PUBLIC = {'/api/health', '/api/echo', '/api/users/status', '/api/users/setup', '/api/users/login'}
MONITOR = {'/api/users/logout', '/api/video/source', '/api/video/next', '/api/waveform/profile',
           '/api/waveform/algorithms', '/api/waveform/acquisition/status'}
OPERATE = {'/api/waveform/open', '/api/video/detection/start', '/api/video/detection/stop'}
REVIEW = {'/api/users/operations', '/api/incidents/list', '/api/incidents/detail', '/api/incidents/view'}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 生命周期内初始化任务和事件中心，确保不同 app 实例相互隔离。
    configure_logging()
    app.state.events = EventHub()
    app.state.jobs = DemoJobs(app.state.events.publish)
    app.state.water_detector = WaterDetectionSession()
    app.state.station_profile = StageProfileStore()
    app.state.video_source = VideoSourceStore()
    app.state.waveform_profile = WaveProfileStore()
    app.state.video_stream = PythonVideoStream(app.state.station_profile)
    root = data_directory()/'recordings'
    app.state.recorder = RecordingHub(root)
    app.state.playback = PlaybackLibrary(root)
    app.state.incidents = IncidentStore(data_directory()/'incidents',
                                        enabled=os.environ.get('ZV_INCIDENT_ARCHIVE') != '0')
    app.state.wave_stream = PythonVideoStream(recorder=app.state.recorder, incidents=app.state.incidents)
    app.state.audit = OperationAudit()
    app.state.user_access = LocalUserAccess()
    app.state.raw_signal = RawSignalSession()
    logger.info("FastAPI is starting")
    try:
        yield
    finally:
        # 先停任务，再关闭事件中心，避免退出时任务仍在广播。
        await run_in_threadpool(app.state.recorder.shutdown)
        app.state.wave_stream.close()
        await run_in_threadpool(app.state.incidents.shutdown)
        app.state.video_stream.close()
        await app.state.jobs.close()
        await app.state.events.close()
        logger.info("FastAPI is shutting down")


def create_app() -> FastAPI:
    app = FastAPI(title="Sample Backend", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # FastAPI 的默认校验错误包含 input，可能被 Electron 的 IPC 异常日志记录。
        return JSONResponse(status_code=422, content={
            'detail': [{'type': error['type']} for error in exc.errors()]})

    @app.middleware("http")
    async def authenticate_api(request: Request, call_next):
        # /api/ 使用会话令牌；/internal/shutdown 由专用控制令牌保护。
        if request.url.path.startswith("/api/"):
            required = session_token()
            supplied = request.headers.get("x-session-token", "")
            # 开发模式令牌为空；发行模式才启用随机令牌校验。
            if required and not hmac.compare_digest(required, supplied):
                return JSONResponse(status_code=401, content={"detail": "INVALID_SESSION"})
        path = request.url.path
        request.state.actor = {'role':'anonymous', 'username':None, 'account_id':None}
        public = path in PUBLIC or (path=='/api/users/dev-login' and getattr(request.app.state,'development',False))
        if path.startswith('/api/') and not public:
            credential = request.headers.get('x-account-token',request.cookies.get('zv_account'))
            try:
                request.state.actor = request.app.state.user_access.identity(credential)
            except AccessDenied:
                return JSONResponse(status_code=403, content={'detail':'LOGIN_REQUIRED'})
        action = ACTIONS.get(request.url.path) if request.method == 'POST' else None
        role = request.state.actor['role']
        code = 500
        try:
            if (path.startswith('/api/') and not public and role != 'developer'
                    and path not in MONITOR and not (role=='operator' and path in OPERATE)
                    and not (role=='supervisor' and path in REVIEW)):
                code = 403
                return JSONResponse(status_code=code, content={'detail':'ROLE_FORBIDDEN'})
            response = await call_next(request)
            code = response.status_code
            return response
        finally:
            # 审计失败不能隐瞒，也不能把已经执行过的命令重放一次。
            try:
                if action:
                    await run_in_threadpool(request.app.state.audit.append, request.state.actor,
                                            getattr(request.state, 'action', action), code)
            except sqlite3.Error:
                logger.error('Operation audit write failed')

    app.include_router(api_router)
    app.include_router(detection_router)
    app.include_router(video_router)
    app.include_router(waveform_router)
    app.include_router(recordings_router)
    app.include_router(incidents_router)
    app.include_router(raw_signal_router)
    app.include_router(users_router)
    app.include_router(stations_router)
    app.include_router(websocket_router)
    app.include_router(control_router)
    return app


app = create_app()
