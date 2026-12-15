"""工位多账号、单活动登录。账号名大小写不敏感，权限只取本机已保存的角色。"""
import re
import unicodedata
from copy import deepcopy
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from sample_backend.core.config import data_directory
from sample_backend.services.water_session import DetectorSettings

ROLES = ('operator','supervisor','developer')
_ITERATIONS = 310_000
_FAILED_LIMIT = 5
_LOCKOUT_SECONDS = 30.0


class AccessDenied(Exception):
    def __init__(self, status_code: int, code: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code


class LocalUserAccess:
    def __init__(self, path: Path | None = None):
        self._path = path or data_directory() / 'users' / 'admin.json'
        self._lock = threading.RLock()
        self._record: dict | None = None
        self._token: str | None = None
        self._username = None
        self._failures = 0
        self._locked_until = 0.0
        if self._path.is_file():
            self._record = json.loads(self._path.read_text(encoding='utf-8'))
            record = self._record
            DetectorSettings.model_validate(record['settings'])
            # 旧哈希与盐原样迁移，不生成默认密码或匿名生产员。
            if record.get('version') == 1:
                accounts = {'admin': self._legacy(record, 'developer')}
                if 'supervisor' in record:
                    accounts['supervisor'] = self._legacy(record['supervisor'], 'supervisor')
                self._record = dict(version=2, accounts=accounts, settings=record['settings'])
            if self._record.get('version') != 2 or self._record['accounts']['admin']['role'] != 'developer':
                raise ValueError('Invalid account database')
            for name, user in self._record['accounts'].items():
                if (name != self._name(name) or user['role'] not in ROLES or not user['id']
                        or len(base64.b64decode(user['salt'], validate=True)) != 16
                        or len(base64.b64decode(user['password_hash'], validate=True)) != 32):
                    raise ValueError('Invalid saved account')
            if record is not self._record:
                self._persist()

    @staticmethod
    def _legacy(data, role):
        return dict(id=secrets.token_hex(16), role=role, salt=data['salt'],
                    password_hash=data['password_hash'])

    @staticmethod
    def _name(value):
        name = unicodedata.normalize('NFKC', value).strip().casefold()
        if not re.fullmatch(r'[\w.-]{1,32}', name) or name in ('.', '..'):
            raise AccessDenied(422, 'INVALID_USERNAME')
        return name

    def _settings(self):
        return DetectorSettings.model_validate(self._record['settings']) if self._record else DetectorSettings()

    def public_status(self) -> dict:
        return {'admin_configured': self._record is not None}

    @staticmethod
    def _digest(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'),
                                  salt, _ITERATIONS)

    def _persist(self) -> None:
        assert self._record is not None
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Restrict the on-disk password hash and settings to the current OS user.
        temporary = self._path.with_name(self._path.name + '.' + secrets.token_hex(6) + '.tmp')
        descriptor = os.open(str(temporary),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                json.dump(self._record, output, ensure_ascii=False, indent=2)
            os.replace(temporary, self._path)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def _credential(self, password, role):
        if role not in ROLES or not 8 <= len(password) <= 128:
            raise AccessDenied(422, 'INVALID_ACCOUNT')
        salt = secrets.token_bytes(16)
        return dict(id=secrets.token_hex(16), role=role, salt=base64.b64encode(salt).decode(),
                    password_hash=base64.b64encode(self._digest(password, salt)).decode())

    def _save(self, record):
        previous = self._record
        self._record = record
        try:
            self._persist()
        except Exception:
            self._record = previous
            raise

    def _session(self, name):
        self._username = name
        self._token = secrets.token_urlsafe(32)
        self._failures = 0
        self._locked_until = 0
        result = dict(username=name, role=self.role, admin_token=self._token)
        if self.role == 'developer':
            result['settings'] = self._settings().model_dump()
        return result

    def configure(self, password):
        with self._lock:
            if self._record is not None:
                raise AccessDenied(409, 'ADMIN_ALREADY_CONFIGURED')
            self._save(dict(version=2, accounts={'admin': self._credential(password,'developer')},
                            settings=DetectorSettings().model_dump()))
            return self._session('admin')

    def development_login(self):
        with self._lock:
            if self._record is None:
                return self.configure(secrets.token_urlsafe(32))
            return self._session('admin')

    def change_password(self, token, password):
        with self._lock:
            self._check(token)
            updated = deepcopy(self._record)
            user = updated['accounts'][self._username]
            user.update(self._credential(password, 'developer'), id=user['id'])
            self._save(updated)
            return {'saved': True}

    @property
    def role(self):
        with self._lock:
            return self._record['accounts'][self._username]['role'] if self._username else 'anonymous'

    def identity(self, token):
        with self._lock:
            if (not token or not token.isascii() or self._token is None
                    or not hmac.compare_digest(token, self._token)):
                raise AccessDenied(403, 'LOGIN_REQUIRED')
            user = self._record['accounts'][self._username]
            return dict(username=self._username, role=user['role'], account_id=user['id'])

    def login(self, username, password):
        with self._lock:
            if self._record is None:
                raise AccessDenied(409, 'ADMIN_NOT_CONFIGURED')
            if time.monotonic() < self._locked_until:
                raise AccessDenied(429, 'LOGIN_LOCKED')
            name = self._name(username)
            accounts = self._record['accounts']
            credential = accounts.get(name, accounts['admin'])
            actual = self._digest(password, base64.b64decode(credential['salt']))
            if not hmac.compare_digest(actual, base64.b64decode(credential['password_hash'])) or name not in accounts:
                self._failures += 1
                if self._failures >= _FAILED_LIMIT:
                    self._locked_until = time.monotonic() + _LOCKOUT_SECONDS
                    raise AccessDenied(429, 'LOGIN_LOCKED')
                raise AccessDenied(401, 'INVALID_CREDENTIALS')
            return self._session(name)

    def require_reader(self, token):
        role = self.identity(token)['role']
        if role not in ('supervisor', 'developer'):
            raise AccessDenied(403, 'REVIEW_REQUIRED')
        return role

    def _check(self, token):
        if self.identity(token)['role'] != 'developer':
            raise AccessDenied(403, 'ADMIN_REQUIRED')

    def require_admin(self, token: str | None) -> None:
        self._check(token)

    def logout(self, token):
        with self._lock:
            self.identity(token)
            self._username = self._token = None
            return {'role': 'anonymous'}

    def accounts(self, token):
        with self._lock:
            self._check(token)
            return [{'username': name, 'role': user['role'], 'id': user['id'],
                     'protected': name in ('admin', self._username)}
                    for name,user in self._record['accounts'].items()]

    def create(self, token, username, password, role):
        with self._lock:
            self._check(token)
            name = self._name(username)
            if name in self._record['accounts']:
                raise AccessDenied(409, 'USERNAME_EXISTS')
            updated = deepcopy(self._record)
            updated['accounts'][name] = self._credential(password, role)
            self._save(updated)
            return {'username': name, 'role': role}

    def delete(self, token, username, account_id):
        with self._lock:
            self._check(token)
            name = self._name(username)
            if name in ('admin', self._username):
                raise AccessDenied(409, 'PROTECTED_ACCOUNT')
            user = self._record['accounts'].get(name)
            if not user or user['id'] != account_id:
                raise AccessDenied(409, 'ACCOUNT_CHANGED')
            updated = deepcopy(self._record)
            del updated['accounts'][name]
            self._save(updated)
            return {'username': name, 'role': user['role']}

    def approved_settings(self, token: str) -> DetectorSettings:
        """Only authenticated administrators may back up device settings."""
        with self._lock:
            self._check(token)
            return self._settings().model_copy()

    def update_settings(self, token: str, settings: DetectorSettings) -> dict:
        with self._lock:
            self._check(token)
            assert self._record is not None
            old = self._record['settings']
            self._record['settings'] = settings.model_dump()
            try:
                self._persist()
            except Exception:
                self._record['settings'] = old
                raise
            return {'settings': self._settings().model_dump()}

    def resolve_detector(self, requested: DetectorSettings | None,
                         token: str | None = None) -> DetectorSettings:
        with self._lock:
            if requested is not None:
                self._check(token)
                return requested.model_copy()
            # Operators always use the last administrator-approved settings;
            # the HTTP guard has already verified the account.
            return self._settings()
