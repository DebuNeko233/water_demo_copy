"""工位操作审计。只记录白名单动作和返回状态，不收集请求体与原始路径。"""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3

from zhuru_wave_backend.core.config import data_directory

ACTIONS = {
    '/api/recordings/storage/save': '更改数据文件夹',
    '/api/recordings/start': '开始原始录制',
    '/api/recordings/stop': '停止原始录制',
    '/api/recordings/open': '打开录制回放',
    '/api/recordings/export': '导出波形区间',
    '/api/users/dev-login': '开发模式登录',
    '/api/users/password': '修改本人密码',
    '/api/users/setup': '初始化开发者',
    '/api/users/login': '账号登录',
    '/api/users/accounts/create': '创建账号',
    '/api/users/accounts/delete': '删除账号',
    '/api/users/logout': '退出登录',
    '/api/video/source/save': '保存数据来源',
    '/api/waveform/profile/save': '保存标定或检测配置',
    '/api/waveform/archive/import': '导入配置',
    '/api/waveform/archive/export': '导出配置',
    '/api/waveform/open': '打开监测会话',
    '/api/video/align': '手动对框',
    '/api/video/detection/start': '开启检测',
    '/api/video/detection/stop': '停止检测',
    '/api/video/seek': '回放定位',
    '/api/video/stop': '关闭会话',
}


class OperationAudit:
    def __init__(self):
        self.path = data_directory() / 'users' / 'operations.sqlite3'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS operations (
                id INTEGER PRIMARY KEY, at TEXT NOT NULL, role TEXT NOT NULL,
                action TEXT NOT NULL, status INTEGER NOT NULL)''')

            columns = {row[1] for row in db.execute('PRAGMA table_info(operations)')}
            for name in ('username','account_id'):
                if name not in columns:
                    db.execute(f'ALTER TABLE operations ADD COLUMN {name} TEXT')
            db.execute('CREATE INDEX IF NOT EXISTS operations_time ON operations(at)')

    def append(self, actor, action, status):
        at = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute('INSERT INTO operations(at,role,action,status,username,account_id) VALUES(?,?,?,?,?,?)',
                       (at, actor['role'], action, status, actor['username'], actor['account_id']))

    def page(self, before, limit):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT * FROM operations WHERE id < ? ORDER BY id DESC LIMIT ?',
                              (before or 2**63-1, limit+1)).fetchall()
        return {'rows': [dict(row) for row in rows[:limit]], 'more': len(rows) > limit}

    def near(self, at):
        # 同一工位的邻近操作仅提供上下文，不推断因果。
        from datetime import timedelta
        stamp = datetime.fromisoformat(at)
        bounds = [(stamp+timedelta(seconds=s)).isoformat(timespec='milliseconds') for s in (-60, 60)]
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('''SELECT * FROM operations WHERE at BETWEEN ? AND ?
                ORDER BY abs(julianday(at)-julianday(?)), id DESC LIMIT 20''', (*bounds, at))
            return sorted((dict(row) for row in rows), key=lambda r: r['id'])
