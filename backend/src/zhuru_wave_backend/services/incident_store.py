"""异常索引与只读证据。索引不保存原始样点，文件名完全由服务端生成。"""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Full, Queue
import sqlite3
from threading import BoundedSemaphore, Thread
from types import SimpleNamespace
from uuid import uuid4

from loguru import logger
import numpy as np

from .scope_render import render
from . import replay_storage
from .wave_storage import output_folder
from .recording_bundle import MAX_ARCHIVE, pack_event, read_event
from .wave_alarm import describe


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      default=lambda x: x.item() if isinstance(x, np.generic) else asdict(x))


def digest(value):
    return sha256(encode(value).encode()).hexdigest()[:16]


def review_titles(info):
    # 保留原规则 ID、版本与已归档的配置，避免把旧规则名中的“区域 2”误读成基线框。
    names = {'区域熵值': '主体轮廓异常'}
    rules = info['profile']['rules']
    for key, label in (('expansion', '外扩'), ('contour', '侧边与顶部'), ('baseline', '基线入侵')):
        if key in rules:
            names[rules[key]['title']] = label
            rules[key]['title'] = label
    info['hits'] = [names.get(title, title) for title in info['hits']]


def snapshot(detector, result):
    settings = asdict(detector.settings)
    rules = {a.key: {'title': a.title, 'mode': mode, 'version': a.version}
             for a, mode in detector.plan.enabled}
    if (result.get('raw_check') or {}).get('mode') == 'decide':
        for rule in rules.values():
            rule['mode'] = 'observe'
        rules['raw_check'] = dict(title='原始波形',mode='decide',version='6')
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
    regions = result['bad_regions']
    baseline_bad = result.get('baseline_bad')
    if 'raw_check' in rules:
        # 原始主判定会清空旧分区的命中信息，归档与报警应使用同一份判定窗。
        hits, regions = describe(result)
        baseline_bad = 7 in regions
        reference = None
    elif result['bad_pairs']:
        regions = describe(result)[1]
    return dict(continuity_unverified=result.get('continuity_unverified', False),
                raw_check=result.get('raw_check'), profile=profile, reference=digest(reference) if reference else None,
                active_layout=result.get('active_layout'), baseline_bad=baseline_bad,
                hits=hits, regions=regions, pairs=result['bad_pairs'],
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
    def __init__(self, root, *, enabled=True, storage=None):
        self.storage = storage
        self.root = root
        self.enabled = enabled
        self.failed = False
        self.jobs = Queue(maxsize=12)
        self.reserved = 0
        self.worker = None
        self.snapshots = {}
        self.replaying = set()
        self.shared = replay_storage.ReplayStorage(self)
        self.compressors = ThreadPoolExecutor(max_workers=2, thread_name_prefix='incident-zstd')
        self.slots = BoundedSemaphore(2)
        try:
            root.mkdir(parents=True, exist_ok=True)
            with self.connection() as db:
                db.execute('''CREATE TABLE IF NOT EXISTS incidents (
                    id INTEGER PRIMARY KEY, uid TEXT UNIQUE NOT NULL, at TEXT NOT NULL,
                    source TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'active',
                    ended TEXT, duration REAL, evidence TEXT NOT NULL DEFAULT 'writing',
                    info TEXT NOT NULL, assets TEXT NOT NULL DEFAULT '{}')''')
                replay_storage.initialize(db)
                # 启动后没有可继续的旧会话，不能把进程中断推断为恢复正常。
                db.execute("UPDATE incidents SET outcome='interrupted' WHERE outcome='active'")
                db.execute("UPDATE incidents SET evidence='partial' WHERE evidence='writing'")
            if enabled:
                self.shared.collect()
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
            if job is not None and job[0] in (self.save_wave, self.save_replays):
                # 只在归档调度线程等空位。最多两个包同时压缩，队列 join 包含写盘和索引提交。
                self.slots.acquire()
                try:
                    self.compressors.submit(self._pack_job, *job)
                except RuntimeError:
                    # 工作线程无法启动时仍由后台调度线程收尾，不阻塞检测线程。
                    self._pack_job(*job)
                job = None
                continue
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

    def _pack_job(self, task, args):
        try:
            task(*args)
        except Exception:
            self.failure()
        finally:
            self.slots.release()
            self.jobs.task_done()

    def shutdown(self):
        if self.worker:
            self.jobs.put(None)
            self.worker.join()
            self.worker = None
        self.compressors.shutdown(wait=True)

    def begin(self, source, detector, result, actor, projection, display=None):
        followups = 1 + int(bool(result.get('signal')))
        if self.jobs.qsize() + self.reserved + followups >= self.jobs.maxsize:
            self.failure()
            return None
        uid = uuid4().hex
        # 在首个 NG 就固定输出根目录，排队、收尾和压缩期间都不能改写目标。
        location = self.storage.current if self.storage else None
        if self._submit(self._begin, uid, now(), source, detector, result, actor, projection, display, location):
            if display and display.get('capture'):
                self.replaying.add(uid)
            self.reserved += followups
            return uid
        return None

    def _begin(self, uid, at, source, detector, result, actor, projection, display, location):
        info = snapshot(detector, result)
        info['actor'] = actor
        info['profile']['projection'] = projection
        info['version'] = digest(info['profile'])
        info['signal'] = bool(result.get('signal'))
        with self.connection() as db:
            assets = {'location': str(location)} if location and location != self.storage.default else {}
            db.execute('INSERT INTO incidents(uid,at,source,info,assets) VALUES(?,?,?,?,?)',
                       (uid, at, source, encode(info), encode(assets)))
        if display and info['signal']:
            self.snapshots[uid] = display
        if not info['signal']:
            with self.connection() as db:
                db.execute("UPDATE incidents SET evidence='partial' WHERE uid=?", (uid,))

    def _write(self, uid, name, data, location=None):
        root = output_folder(Path(location), 'incidents') if location else self.root
        path = root / (uid + '.' + name)
        temp = root / (path.name + '.tmp')
        try:
            with temp.open('xb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return dict(size=len(data), sha=sha256(data).hexdigest())

    def save_wave(self, uid, meta, values, ttl=None, index=None):
        display = self.snapshots.pop(uid, None)
        with self.connection() as db:
            row = db.execute('SELECT info,assets,at,source FROM incidents WHERE uid=?', (uid,)).fetchone()
        if row is None:
            return
        assets, info = json.loads(row['assets']), json.loads(row['info'])
        location = assets.get('location')
        state = 'partial'
        try:
            if values is not None:
                values = values() if callable(values) else values
                info['wave'] = dict(meta, count=len(values))
                if ttl is not None:
                    info['gate'] = base64.b64encode(np.packbits(ttl < .2)).decode('ascii')
                payload = pack_event(row, info, values, ttl, index, display)
                assets['tar.zst'] = self._write(uid, 'tar.zst', payload, location)
                state = 'partial' if meta['truncated'] else 'complete'
            elif display:
                assets['scope'] = self._write(uid, 'scope', encode(display).encode(), location)
        except Exception:
            self.failure()
            # 压缩或写盘失败仍尝试保全数值证据，不把失败标为完整。
            try:
                if isinstance(values, np.ndarray):
                    assets['wave'] = self._write(uid, 'wave', values.astype('<f8', copy=False).tobytes(), location)
                if display:
                    assets['scope'] = self._write(uid, 'scope', encode(display).encode(), location)
            except Exception:
                self.failure()
        # 回放和同步波形可由不同线程先后写完，仅合并本次生成的文件。
        assets.pop('replay.zst', None)
        with self.connection() as db:
            db.execute('UPDATE incidents SET info=?,assets=json_patch(assets,?),evidence=? WHERE uid=?',
                       (encode(info), encode(assets), state, uid))

    def queue_replays(self, clips):
        # 保留已接受事件的同步采样和结束状态所需的队列位置。
        if (self.jobs.qsize() + self.reserved < self.jobs.maxsize
                and self._submit(self.save_replays, clips)):
            return
        self.failure()
        self.replaying.difference_update(uid for uid, _, _ in clips)

    def save_replays(self, clips):
        for uid, anchor, frames in clips:
            try:
                if len(frames) > 1:
                    self.shared.save(uid, anchor, frames, encode)
            except Exception:
                # 单条失败不阻断本批剩余事件，未提交的块会在下次写入时重新生成。
                self.failure()
            finally:
                self.replaying.discard(uid)

    def replay(self, event_id):
        with self.connection() as db:
            row = db.execute('SELECT uid,assets FROM incidents WHERE id=?', (event_id,)).fetchone()
        if row is None:
            raise LookupError
        spec = json.loads(row['assets']).get('replay.zst')
        if not spec:
            return b'{"pending":true}' if row['uid'] in self.replaying else b'{"pending":false}'
        return self.shared.read(row, spec)

    def resume(self, uid):
        # 复用首段的波形和回放，只需为本段结束时的状态更新预留一个队列位置。
        if self.jobs.qsize() + self.reserved + 1 >= self.jobs.maxsize:
            self.failure()
            return False
        if not self._submit(self.finish, uid, 'active', None, None):
            return False
        self.reserved += 1
        return True

    def finish(self, uid, outcome, ended, duration):
        with self.connection() as db:
            db.execute('UPDATE incidents SET outcome=?,ended=?,duration=? WHERE uid=?',
                       (outcome, ended, duration, uid))

    def _read(self, row, name, spec):
        location = json.loads(row['assets']).get('location')
        root = Path(location) / 'incidents' if location else self.root
        path = root / (row['uid'] + '.' + name)
        try:
            if location and (not root.is_absolute() or root.resolve(strict=True) != root):
                return None
            if path.is_symlink() or path.stat().st_size != spec['size'] or spec['size'] > MAX_ARCHIVE:
                return None
            data = path.read_bytes()
            if sha256(data).hexdigest() == spec['sha']:
                return data
        except (OSError, RuntimeError):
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
        # 旧档只写了“原始波形”。用随档案保留的证据恢复标注，不套用当前阈值或改写原文件。
        if (info.get('raw_check') or {}).get('mode') == 'decide' and not info['regions']:
            titles, regions = describe(info)
            if regions:
                info.update(hits=titles, regions=regions, baseline_bad=7 in regions)
        elif info.get('pairs'):
            info['regions'] = describe(dict(bad_regions=info['regions'], bad_pairs=info['pairs']))[1]
        review_titles(info)
        wave_data, display = self._evidence(row, assets, detail=True)
        missing = (bool(info.get('wave')) and wave_data is None) or ('scope' in assets and display is None)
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
        if missing and 'location' in assets:
            # 移动硬盘暂时离线时不永久修改索引，重连后可重新校验。
            state = 'partial'
        elif missing:
            state = 'partial'
            with self.connection() as db:
                db.execute("UPDATE incidents SET evidence='partial' WHERE id=? AND evidence='complete'",
                           (event_id,))
        return dict(id=event_id, at=row['at'], source=row['source'], outcome=row['outcome'],
                    ended=row['ended'], duration=row['duration'], evidence=state,
                    continuity_unverified=info.get('continuity_unverified', False),
                    raw_check=info.get('raw_check'), actor=info.get('actor'), rules=info['profile']['rules'], operations=audit.near(row['at']),
                    wave={k:v for k,v in wave.items() if k not in ('cuts','breaks')} if wave else None,
                    replay='ready' if 'replay.zst' in assets else 'pending' if row['uid'] in self.replaying else None,
                    display=display, reconstructed=reconstructed and display is not None,
                    layout=info.get('active_layout') or info['profile'].get('layout'),
                    baseline_bad=info.get('baseline_bad', 7 in info['regions']),
                    **{k: info[k] for k in ('hits','regions','pairs','time_s','frame','version',
                                             'reference','signal','abnormal_s','reports','baseline_pixels')})

    def _evidence(self, row, assets, *, detail):
        if 'tar.zst' in assets:
            payload = self._read(row, 'tar.zst', assets['tar.zst'])
            if payload:
                try:
                    return read_event(payload, detail=detail)
                except (ValueError, KeyError, TypeError):
                    pass
            return None, None
        # 旧记录只读数值文件，不再读取存档图。
        wave = self._read(row, 'wave', assets['wave']) if 'wave' in assets else None
        scope = self._read(row, 'scope', assets['scope']) if detail and 'scope' in assets else None
        return wave, json.loads(scope) if scope else None

    def view(self, event_id, start, count, mode, cursor):
        with self.connection() as db:
            row = db.execute('SELECT * FROM incidents WHERE id=?', (event_id,)).fetchone()
        if row is None:
            raise LookupError
        data, _ = self._evidence(row, json.loads(row['assets']), detail=False)
        if data is None:
            raise LookupError
        return wave_plot(json.loads(row['info']), row['source'], data, start, count, mode, cursor)
