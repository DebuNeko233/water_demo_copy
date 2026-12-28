"""按事件限定的只读接口。凭据逐次校验，不接受路径、录制 ID 或会话号。"""
import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .users import execute

router = APIRouter(prefix='/api/incidents')


class Reader(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    admin_token: str = Field(min_length=1, max_length=128)


class Page(Reader):
    before: int | None = Field(default=None, ge=1, lt=2**63)
    limit: int = Field(default=30, ge=1, le=50)


class Event(Reader):
    id: int = Field(ge=1, lt=2**63)


class Window(Event):
    start: int = Field(default=0, ge=0, lt=1_000_000)
    count: int = Field(default=20000, ge=1, le=1_000_000)
    cursor: int = Field(default=0, ge=0, lt=1_000_000)
    mode: Literal['split','xy'] = 'split'


def read(request, body, callback):
    state = request.app.state
    execute(lambda: state.user_access.require_reader(body.admin_token))
    try:
        result = callback(state.incidents)
    except LookupError:
        raise HTTPException(404, 'INCIDENT_NOT_FOUND') from None
    except ValueError:
        raise HTTPException(422, 'INVALID_INCIDENT_WINDOW') from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, 'INCIDENT_STORE_UNAVAILABLE') from None
    execute(lambda: state.user_access.require_reader(body.admin_token))
    return result


@router.post('/list')
def page(body: Page, request: Request):
    return read(request, body, lambda store: store.page(body.before, body.limit))


@router.post('/detail')
def detail(body: Event, request: Request):
    result = read(request, body, lambda store: store.detail(body.id, request.app.state.audit))
    result['can_view_rules'] = request.state.actor['role'] == 'developer'
    if not result['can_view_rules']:
        # 保留现场可见的异常现象、两框标注和回放，不下发检测配置与规则诊断。
        result.update(raw_check=None, rules={}, reports={}, reference=None, version='',
                      pairs=[], baseline_pixels=None)
    return result


@router.post('/view')
def view(body: Window, request: Request):
    return read(request, body, lambda store: store.view(body.id, body.start, body.count, body.mode, body.cursor))


@router.post('/replay')
def replay(body: Event, request: Request):
    payload = read(request, body, lambda store: store.replay(body.id))
    return Response(payload, media_type='application/json')
