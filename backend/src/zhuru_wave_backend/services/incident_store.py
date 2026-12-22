"""异常索引与只读证据。索引不保存原始样点，文件名完全由服务端生成。"""
import base64
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from queue import Full, Queue
import sqlite3
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import cv2
from loguru import logger
import numpy as np

from .scope_render import render
from .waveform_detection import render_waveform_frame


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      default=lambda x: x.item() if isinstance(x, np.generic) else asdict(x))


def digest(value):
    return sha256(encode(value).encode()).hexdigest()[:16]


def snapshot(detector, result):
    settings = asdict(detector.settings)
    rules = {a.key: {'title': a.title, 'mode': mode, 'version': a.version}
             for a, mode in detector.plan.enabled}
    if result.get('raw_check',{}).get('mode') == 'decide':
        for rule in rules.values():
            rule['mode'] = 'observe'
        rules['raw_check'] = dict(title='原始波形',mode='decide',version='5')
    profile = dict(layout=asdict(detector.layout) if detector.layout else None, settings=settings, rules=rules)
    hits = [rules[key]['title'] for key in result['triggered_algorithms'] if key in rules]
    if not settings['role_detection']:
        if any(n != 7 for n in result['bad_regions']):
            hits.append('区域熵值')
        if result['bad_pairs']:
            hits.append('镜像对称性')
    if result['baseline_bad'] and 'baseline' not in result['triggered_algorithms']:
        hits.append('基线越界')
    reference = settings['role_reference'] if settings['role_detection'] else settings['entropy_ranges']
    if 'raw_check' in rules:
        reference = None
    return dict(continuity_unverified=result.get('continuity_unverified', False),
                raw_check=result.get('raw_check'), profile=profile, reference=digest(reference) if reference else None,
                active_layout=result.get('active_layout'), baseline_bad=result.get('baseline_bad'),
                hits=hits, regions=result['bad_regions'], pairs=result['bad_pairs'],
                reports=result['algorithms'], baseline_pixels=result['baseline_pixels'],
                entropy=result['entropy'], symmetry=result['symmetry'], frame=result['frame_index'],
                time_s=result['time_s'], abnormal_s=result['abnormal_run_s'])


def wave_plot(info, source, data, start, count, mode, cursor, *, preview=False):
    meta = info['wave']
    samples = np.frombuffer(data, dtype='<f8').reshape(-1, 3)
    if start >= len(samples) or cursor >= min(count, len(samples)-start):
        raise ValueError
    block = samples[start:start+count]
    req = SimpleNamespace(mode=mode, start=0, channels=['X1','Y1'], x='X1', y='Y1', ttl=None)
    evidence = dict(geometry=meta['geometry'], times=block[:, 0], cursor=cursor, preview=preview,
                    unit='a.u.' if source in ('demo','live_demo') else '')
    cuts = [i-start for i in meta.get('cuts', ()) if start < i < start+len(block)]
    if mode == 'xy' and info.get('gate'):
        bits = np.frombuffer(base64.b64decode(info['gate']), dtype='u1')
        evidence['gate'] = np.unpackbits(bits)[start:start+len(block)].astype(bool)
    bounds = None
    projection = info['profile'].get('projection')
    if preview and projection:
        bounds = [projection[k] for k in ('scan_min','scan_max','beam_min','beam_max')]
    shot = render((block[:, 1:], req.channels, meta['rate'], None, meta['first']+start, cuts, True),
                  req, evidence=evidence, bounds=bounds)
    t, x, y = block[cursor]
    return dict(display=shot['display'], start=start, count=len(block), sample=meta['first']+start+cursor,
                t=t, scan=x, beam=y, begin=block[0, 0], end=block[-1, 0])


class IncidentStore:
    def __init__(self, root, *, enabled=True):
        self.root = root
        self.enabled = enabled
        self.failed = False
        self.jobs = Queue(maxsize=12)
        self.reserved = 0
        self.worker = None
        try:
            root.mkdir(parents=True, exist_ok=True)
            with self.connection() as db:
                db.execute('''CREATE TABLE IF NOT EXISTS incidents (
                    id INTEGER PRIMARY KEY, uid TEXT UNIQUE NOT NULL, at TEXT NOT NULL,
                    source TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'active',
                    ended TEXT, duration REAL, evidence TEXT NOT NULL DEFAULT 'writing',
                    info TEXT NOT NULL, assets TEXT NOT NULL DEFAULT '{}')''')
                # 启动后没有可继续的旧会话，不能把进程中断推断为恢复正常。
                db.execute("UPDATE incidents SET outcome='interrupted' WHERE outcome='active'")
                db.execute("UPDATE incidents SET evidence='partial' WHERE evidence='writing'")
            if enabled:
                self.worker = Thread(target=self._run, name='incident-writer', daemon=True)
                self.worker.start()
        except (OSError, sqlite3.Error):
            self.failure()

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.root/'index.sqlite3', timeout=2)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def failure(self):
        if not self.failed:
            logger.error('Incident archive incomplete or unavailable')
        self.failed = True

    def _submit(self, task, *args):
        if not self.worker:
            return False
        try:
            self.jobs.put_nowait((task, args))
            return True
        except Full:
            self.failure()
            return False

    def submit_followup(self, task, *args):
        # 单一生产者持有波形会话锁。已入队的事件必须能写入尾窗与结束状态。
        self.reserved -= 1
        self._submit(task, *args)

    def _run(self):
        while True:
            job = self.jobs.get()
            try:
                if job is None:
                    return
                task, args = job
                task(*args)
            except Exception:
                self.failure()
            finally:
                job = args = None
                self.jobs.task_done()

    def shutdown(self):
        if self.worker:
            self.jobs.put(None)
            self.worker.join()
            self.worker = None

    def begin(self, source, detector, result, frame, actor, projection, display=None):
        followups = 1 + int(bool(result.get('signal')))
        if self.jobs.qsize() + self.reserved + followups >= self.jobs.maxsize:
            self.failure()
            return None
        uid = uuid4().hex
        if self._submit(self._begin, uid, now(), source, detector, result, frame, actor, projection, display):
            self.reserved += followups
            return uid
        return None

    def _begin(self, uid, at, source, detector, result, frame, actor, projection, display):
        info = snapshot(detector, result)
        info['actor'] = actor
        info['profile']['projection'] = projection
        info['version'] = digest(info['profile'])
        info['signal'] = bool(result.get('signal'))
        with self.connection() as db:
            db.execute('INSERT INTO incidents(uid,at,source,info) VALUES(?,?,?,?)',
                       (uid, at, source, encode(info)))
        assets = {}
        for name in ('original', 'annotated'):
            try:
                image = frame if name == 'original' else render_waveform_frame(frame, detector.layout, result)
                ok, png = cv2.imencode('.png', image)
                if not ok:
                    raise ValueError('png')
                assets[name] = self._write(uid, name, png.tobytes())
            except Exception:
                self.failure()
        if display:
            try:
                assets['scope'] = self._write(uid, 'scope', encode(display).encode())
            except Exception:
                self.failure()
        state = 'writing' if info['signal'] else ('complete' if len(assets) == 2 else 'partial')
        with self.connection() as db:
            db.execute('UPDATE incidents SET assets=?, evidence=? WHERE uid=?', (encode(assets), state, uid))

    def _write(self, uid, name, data):
        path = self.root / (uid + '.' + name)
        temp = path.with_suffix('.' + name + '.tmp')
        try:
            with temp.open('xb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return dict(size=len(data), sha=sha256(data).hexdigest())

    def save_wave(self, uid, meta, values, gate=None):
        with self.connection() as db:
            row = db.execute('SELECT info,assets FROM incidents WHERE uid=?', (uid,)).fetchone()
        if row is None:
            return
        assets, info = json.loads(row['assets']), json.loads(row['info'])
        try:
            if values is not None:
                # 同步三列为源时间、SCAN 和 BEAM，不保存插值或屏幕抽稀结果。
                values = values() if callable(values) else values
                assets['wave'] = self._write(uid, 'wave', values.astype('<f8', copy=False).tobytes())
                info['wave'] = dict(meta, count=len(values))
                if gate is not None and not gate.all():
                    info['gate'] = base64.b64encode(np.packbits(gate)).decode('ascii')
        except Exception:
            self.failure()
        complete = {'original', 'annotated', 'wave'} <= assets.keys() and not meta['truncated']
        state = 'complete' if complete else 'partial'
        with self.connection() as db:
            db.execute('UPDATE incidents SET info=?,assets=?,evidence=? WHERE uid=?',
                       (encode(info), encode(assets), state, uid))

    def finish(self, uid, outcome, ended, duration):
        with self.connection() as db:
            db.execute('UPDATE incidents SET outcome=?,ended=?,duration=? WHERE uid=?',
                       (outcome, ended, duration, uid))

    def _read(self, row, name, spec):
        path = self.root / (row['uid'] + '.' + name)
        try:
            if path.is_symlink() or path.stat().st_size != spec['size'] or spec['size'] > 24_000_000:
                return None
            data = path.read_bytes()
            if sha256(data).hexdigest() == spec['sha']:
                return data
        except OSError:
            pass
        return None

    def page(self, before, limit):
        with self.connection() as db:
            rows = db.execute('''SELECT id,at,source,outcome,ended,duration,evidence
                FROM incidents WHERE id < ? ORDER BY id DESC LIMIT ?''',
                              (before or 2**63-1, limit+1)).fetchall()
        return dict(rows=[dict(row) for row in rows[:limit]], more=len(rows)>limit,
                    enabled=self.enabled, failed=self.failed)

    def detail(self, event_id, audit):
        with self.connection() as db:
            row = db.execute('SELECT * FROM incidents WHERE id=?', (event_id,)).fetchone()
        if row is None:
            raise LookupError
        info, assets = json.loads(row['info']), json.loads(row['assets'])
        images = {}
        display = wave_data = None
        missing = []
        for name, spec in assets.items():
            data = self._read(row, name, spec)
            if data is None:
                missing.append(name)
            elif name == 'wave':
                wave_data = data
            elif name == 'scope':
                display = json.loads(data)
            else:
                images[name] = base64.b64encode(data).decode('ascii')
        wave = info.get('wave') if wave_data is not None else None
        reconstructed = False
        if display is None and wave and info['profile'].get('projection'):
            # 旧档没有首帧数值快照。只取已有判定窗与实际归档的交集，不拼接前后文。
            lo, hi = wave['geometry']
            start = max(0, lo-wave['first'])
            count = min(wave['count'], hi-wave['first']) - start
            if count > 0:
                display = wave_plot(info, row['source'], wave_data, start, count, 'xy', 0,
                                    preview=True)['display']
                reconstructed = True
        if display and not any(any(batch['paths']) for batch in display['batches']):
            display = None
        state = row['evidence']
        if missing:
            state = 'partial'
            with self.connection() as db:
                db.execute("UPDATE incidents SET evidence='partial' WHERE id=? AND evidence='complete'",
                           (event_id,))
        return dict(id=event_id, at=row['at'], source=row['source'], outcome=row['outcome'],
                    ended=row['ended'], duration=row['duration'], evidence=state, images=images,
                    continuity_unverified=info.get('continuity_unverified', False),
                    raw_check=info.get('raw_check'), actor=info.get('actor'), rules=info['profile']['rules'], operations=audit.near(row['at']),
                    wave={k:v for k,v in wave.items() if k != 'cuts'} if wave else None,
                    display=display, reconstructed=reconstructed and display is not None,
                    layout=info.get('active_layout') or info['profile'].get('layout'),
                    baseline_bad=info.get('baseline_bad', 7 in info['regions']),
                    **{k: info[k] for k in ('hits','regions','pairs','time_s','frame','version',
                                             'reference','signal','abnormal_s','reports','baseline_pixels')})

    def view(self, event_id, start, count, mode, cursor):
        with self.connection() as db:
            row = db.execute('SELECT * FROM incidents WHERE id=?', (event_id,)).fetchone()
        if row is None:
            raise LookupError
        spec = json.loads(row['assets']).get('wave')
        data = self._read(row, 'wave', spec) if spec else None
        if data is None:
            raise LookupError
        return wave_plot(json.loads(row['info']), row['source'], data, start, count, mode, cursor)
