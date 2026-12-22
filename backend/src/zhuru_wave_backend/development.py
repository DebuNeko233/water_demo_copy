"""仅由 --dev 加载。本地随机凭证在热重载时轮换，发行版不注册此路由。"""
import hmac
import os
from pathlib import Path
import secrets
import sys

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from .core.config import session_token
from .main import create_app


class DevelopmentLogin(BaseModel):
    key: str = Field(min_length=64, max_length=64, pattern='^[0-9a-f]+$')


def development_app(directory):
    if session_token() or os.environ.get('APP_CONTROL_TOKEN'):
        raise RuntimeError('Managed runtime cannot use development login')
    app = create_app()
    key = secrets.token_hex(32)
    path = directory / '.zv-dev-login'
    temp = path.with_suffix('.'+secrets.token_hex(8))
    with os.fdopen(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as output:
        output.write(key)
    os.replace(temp, path)

    @app.post('/api/users/dev-login')
    def login(body: DevelopmentLogin, request: Request):
        if session_token() or not hmac.compare_digest(body.key, key):
            raise HTTPException(403, 'DEV_LOGIN_DENIED')
        result = request.app.state.user_access.development_login()
        request.state.actor = request.app.state.user_access.identity(result['admin_token'])
        return result

    app.state.development = True
    return app


def start():
    return development_app(Path(sys.prefix))
