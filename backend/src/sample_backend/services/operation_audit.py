"""工位操作审计。只记录白名单动作和返回状态，不收集请求体与原始路径。"""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3

from sample_backend.core.config import data_directory

ACTIONS = {
    '/api/recordings/start': '开始原始录制',
    '/api/recordings/stop': '停止原始录制',
    '/api/recordings/open': '打开录制回放',
    '/api/recordings/export': '导出波形区间',
    '/api/users/setup': '初始化开发者',
    '/api/users/login': '开发者登录',
    '/api/users/supervisor/login': '主管登录',
    '/api/users/supervisor/password': '设置主管密码',
    '/api/users/logout': '退出岗位',
    '/api/video/source/save': '保存数据来源',
    '/api/waveform/profile/save': '保存标定或检测配置',
    '/api/waveform/archive/import': '导入配置',
    '/api/waveform/archive/export': '导出配置',
    '/api/waveform/open': '打开监测会话',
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

    def append(self, role, action, status):
        at = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute('INSERT INTO operations(at,role,action,status) VALUES(?,?,?,?)',
                       (at, role, action, status))

    def page(self, before, limit):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT * FROM operations WHERE id < ? ORDER BY id DESC LIMIT ?',
                              (before or 2**63-1, limit+1)).fetchall()
        return {'rows': [dict(row) for row in rows[:limit]], 'more': len(rows) > limit}
