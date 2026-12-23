"""每条异常保存自己的时间轴。重叠的显示点按目录共用不可变 Zstd 文件。"""
import json
from pathlib import Path
import re
from threading import Lock
from uuid import uuid4

from .incident_replay import compress, split_replay, unpack_replay
from .recording_bundle import MAX_ARCHIVE

PART_BYTES = 3 << 20
MAGIC = b'ZVR2\n'
PART = 'rblk.zst'


def initialize(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS replay_blocks (
            id TEXT PRIMARY KEY, location TEXT, size INTEGER NOT NULL, sha TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS replay_links (
            uid TEXT NOT NULL, block TEXT NOT NULL, PRIMARY KEY(uid, block));
        CREATE INDEX IF NOT EXISTS replay_by_block ON replay_links(block);
        CREATE TRIGGER IF NOT EXISTS release_replay AFTER DELETE ON incidents
            BEGIN DELETE FROM replay_links WHERE uid=OLD.uid; END;
    ''')


def _root(root, location):
    return Path(location) / 'incidents' if location else root


def _remove(root, location, key, suffix):
    folder = _root(root, location)
    if not re.fullmatch('[0-9a-f]{32}', key):
        raise ValueError('无效回放标识')
    if location and (not folder.is_absolute() or folder.resolve(strict=True) != folder):
        raise ValueError('数据目录不可用')
    (folder / (key + '.' + suffix)).unlink(missing_ok=True)


def _plan(batches, location, encode, write):
    # 仅新出现的批次进入编码器。每段保存完整批次，以字节范围恢复原来的批次顺序。
    pending, buffer = {}, bytearray()
    for batch in batches:
        if location in batch.stored:
            continue
        data = encode(batch.data).encode()
        if buffer and len(buffer) + len(data) + 1 > PART_BYTES:
            write(key, bytes(buffer))
            buffer.clear()
        if not buffer:
            key = uuid4().hex
        else:
            buffer.extend(b',')
        pending[batch] = (key, len(buffer), len(data))
        buffer.extend(data)
    if buffer:
        write(key, bytes(buffer))
    ranges = []
    for batch in batches:
        key, start, size = pending.get(batch) or batch.stored[location]
        if ranges and ranges[-1][0] == key and ranges[-1][2] + 1 == start:
            ranges[-1][2] = start + size
        else:
            ranges.append([key, start, start + size])
    return pending, ranges


class ReplayStorage:
    def __init__(self, store):
        self.store = store
        self.lock = Lock()

    def collect(self):
        # 只回收本索引中已无引用的块。移动盘离线时保留索引，重连后再试。
        with self.lock, self.store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            orphaned = db.execute('''SELECT id,location FROM replay_blocks b WHERE NOT EXISTS
                (SELECT 1 FROM replay_links l WHERE l.block=b.id)''').fetchall()
            for key, location in orphaned:
                try:
                    _remove(self.store.root, location, key, PART)
                except (ValueError, OSError, RuntimeError):
                    continue
                db.execute('DELETE FROM replay_blocks WHERE id=?', (key,))

    def save(self, uid, anchor, frames, encode):
        timeline, batches = split_replay(anchor, frames)
        # 相邻事件可能由两个压缩线程同时取到。写锁只约束回放，不占用检测锁。
        with self.lock:
            with self.store.connection() as db:
                row = db.execute('SELECT assets FROM incidents WHERE uid=?', (uid,)).fetchone()
            if row is None:
                return
            location = json.loads(row['assets']).get('location')
            created = {}

            def write(key, data):
                created[key] = self.store._write(key, PART, compress(data), location)

            manifest = None
            try:
                pending, ranges = _plan(batches, location, encode, write)
                header = encode(timeline).encode()
                if len(header) + sum(b-a+1 for _, a, b in ranges) + 16 > MAX_ARCHIVE:
                    raise ValueError('回放超出大小上限')
                payload = MAGIC + encode(ranges).encode() + b'\n' + header
                manifest = self.store._write(uid, 'replay.zst', compress(payload), location)
                with self.store.connection() as db:
                    if not db.execute('UPDATE incidents SET assets=json_patch(assets,?) WHERE uid=?',
                                      (encode({'replay.zst': manifest}), uid)).rowcount:
                        raise LookupError
                    db.executemany('INSERT INTO replay_blocks VALUES(?,?,?,?)',
                                   [(k, location, v['size'], v['sha']) for k, v in created.items()])
                    db.executemany('INSERT INTO replay_links VALUES(?,?)',
                                   [(uid, k) for k in {r[0] for r in ranges}])
            except Exception:
                for key in created:
                    _remove(self.store.root, location, key, PART)
                if manifest:
                    _remove(self.store.root, location, uid, 'replay.zst')
                raise
            # 事务提交后才允许后续事件复用，失败时不污染其他待写片段。
            for batch, ref in pending.items():
                batch.stored[location] = ref

    def read(self, row, spec):
        raw = unpack_replay(self.store._read(row, 'replay.zst', spec))
        if not raw.startswith(MAGIC):
            return raw  # 旧版单事件回放
        with self.store.connection() as db:
            blocks = {r['id']: r for r in db.execute('''SELECT b.* FROM replay_blocks b
                JOIN replay_links l ON b.id=l.block WHERE l.uid=?''', (row['uid'],))}
        ranges, header = raw[len(MAGIC):].split(b'\n', 1)
        location = json.loads(row['assets']).get('location')
        # 仅拼接本事件请求的完整批次，不将同一块中其他事件的数据返回前端。
        result = bytearray(header[:-1] + b',"batches":[')
        previous = None
        for index, (key, start, end) in enumerate(json.loads(ranges)):
            if key != previous:
                block = blocks[key]
                if block['location'] != location or not re.fullmatch('[0-9a-f]{32}', key):
                    raise LookupError
                source = dict(uid=key, assets=row['assets'])
                data = unpack_replay(self.store._read(source, PART, block))
                previous = key
            if not 0 <= start < end <= len(data) or len(result)+end-start+3 > MAX_ARCHIVE:
                raise LookupError
            if index:
                result.extend(b',')
            result.extend(memoryview(data)[start:end])
        result.extend(b']}')
        return bytes(result)
