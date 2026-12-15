"""本地账号登录与开发者账户管理。"""
from typing import Literal
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from sample_backend.services.user_access import AccessDenied
from sample_backend.services.water_session import DetectorSettings

router = APIRouter(prefix='/api/users')


class StrictInput(BaseModel):
    model_config = ConfigDict(extra='forbid')


class PasswordInput(StrictInput):
    password: str = Field(min_length=8, max_length=128)


class Login(PasswordInput):
    username: str = Field(min_length=1, max_length=32)


class LogoutInput(StrictInput):
    admin_token: str = Field(min_length=1, max_length=128)


class OwnPassword(PasswordInput, LogoutInput):
    pass


@router.post('/password')
def password(body: OwnPassword, request: Request):
    return execute(lambda: request.app.state.user_access.change_password(body.admin_token,body.password))


class CreateAccount(Login, LogoutInput):
    role: Literal['operator','supervisor','developer']


class DeleteAccount(LogoutInput):
    username: str = Field(min_length=1, max_length=32)
    id: str = Field(pattern='^[a-f0-9]{32}$')


class SettingsInput(LogoutInput):
    settings: DetectorSettings


def execute(callback):
    try:
        return callback()
    except AccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except OSError:
        raise HTTPException(503, 'ACCOUNT_STORAGE_ERROR') from None


@router.get('/status')
def user_status(request: Request):
    access = request.app.state.user_access
    status = access.public_status()
    token = request.headers.get('x-account-token', request.cookies.get('zv_account'))
    try:
        if access.identity(token)['role'] == 'developer':
            status['settings'] = access.approved_settings(token).model_dump()
    except AccessDenied:
        pass
    return status


def sign_in(request, response, callback):
    session = execute(callback)
    request.state.actor = request.app.state.user_access.identity(session['admin_token'])
    response.set_cookie('zv_account', session['admin_token'], httponly=True, samesite='strict', path='/api')
    return session


@router.post('/setup')
def admin_setup(body: PasswordInput, request: Request, response: Response):
    return sign_in(request,response,lambda: request.app.state.user_access.configure(body.password))


@router.post('/login')
def login(body: Login, request: Request, response: Response):
    return sign_in(request,response,lambda: request.app.state.user_access.login(body.username,body.password))


@router.post('/logout')
def logout(body: LogoutInput, request: Request, response: Response):
    result = execute(lambda: request.app.state.user_access.logout(body.admin_token))
    response.delete_cookie('zv_account', path='/api')
    return result


@router.post('/accounts')
def accounts(body: LogoutInput, request: Request):
    return execute(lambda: request.app.state.user_access.accounts(body.admin_token))


@router.post('/accounts/create')
def create(body: CreateAccount, request: Request):
    user = execute(lambda: request.app.state.user_access.create(
        body.admin_token, body.username, body.password, body.role))
    request.state.action = '创建账号 · '+user['username']
    return user


@router.post('/accounts/delete')
def delete(body: DeleteAccount, request: Request):
    user = execute(lambda: request.app.state.user_access.delete(body.admin_token, body.username, body.id))
    request.state.action = '删除账号 · '+user['username']
    return user


@router.post('/settings')
def admin_save_settings(body: SettingsInput, request: Request):
    return execute(lambda: request.app.state.user_access.update_settings(body.admin_token, body.settings))


class AuditQuery(LogoutInput):
    before: int | None = Field(default=None, ge=1, lt=2**63)
    limit: int = Field(default=50, ge=1, le=100)


@router.post('/operations')
def operations(body: AuditQuery, request: Request):
    execute(lambda: request.app.state.user_access.require_reader(body.admin_token))
    return request.app.state.audit.page(body.before, body.limit)


@router.post('/developer/check')
def developer(body: LogoutInput, request: Request):
    execute(lambda: request.app.state.user_access.require_admin(body.admin_token))
    return {'authorized': True}
