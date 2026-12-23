"""验证重叠、独立回放索引、历史兼容和最后引用的释放。"""
import json
from uuid import uuid4

import pytest

from zhuru_wave_backend.services.incident_replay import ReplayBuffer, compress
from zhuru_wave_backend.services.incident_store import IncidentStore


@pytest.fixture
def store(tmp_path):
    archive = IncidentStore(tmp_path/'incidents')
    try:
        yield archive
    finally:
        archive.shutdown()


def event(store, location=None):
    uid = uuid4().hex
    assets = {'location': str(location.resolve())} if location else {}
    with store.connection() as db:
        db.execute("INSERT INTO incidents(uid,at,source,info,assets) VALUES(?,'','demo','{}',?)",
                   (uid, json.dumps(assets)))
    return uid


def feed(store, anchors, count):
    buffer = ReplayBuffer(store)
    previous = None
    for i in range(count):
        batch = dict(start=i, stop=i+1, paths=['A'*12])
        result = dict(frame_index=i, status='NG' if i in anchors else 'OK', bad_regions=[])
        display = dict(batches=[previous, batch] if previous else [batch])
        buffer.add(i/30, result, display, None, anchors.get(i))
        previous = batch
    buffer.reset()
    store.jobs.join()


def test_overlapping_clips_are_isolated_and_last_reference_releases_blocks(store):
    feed(store, {120:event(store), 150:event(store)}, 241)
    assert not store.failed
    for i, start in [(1, 30), (2, 60)]:
        clip = json.loads(store.replay(i))
        assert len(clip['frames']) == 181 and len(clip['warmup']) == 6
        assert clip['frames'][90]['time'] == 0
        assert [b['start'] for b in clip['batches']] == list(range(start-7, start+181))
        for frame in clip['frames']:
            assert [clip['batches'][j]['start'] for j in frame['indices']] == [frame['frame']-1,frame['frame']]
    with store.connection() as db:
        shared = db.execute('SELECT block FROM replay_links GROUP BY block HAVING count(*)=2').fetchall()
        assert shared
        db.execute('DELETE FROM incidents WHERE id=1')
    store.shared.collect()
    assert json.loads(store.replay(2))['frames'][90]['frame'] == 150
    assert all((store.root/(row[0]+'.rblk.zst')).exists() for row in shared)
    with store.connection() as db:
        db.execute('DELETE FROM incidents WHERE id=2')
    store.shared.collect()
    assert not list(store.root.glob('*.rblk.zst'))


def test_coincident_clips_at_stop_exceed_job_queue_capacity(store):
    count = store.jobs.maxsize + 3
    feed(store, {i*2:event(store) for i in range(count)}, 40)
    assert not store.failed
    assert len(list(store.root.glob('*.rblk.zst'))) == 1
    for i in range(count):
        frames = json.loads(store.replay(i+1))['frames']
        assert frames[i*2]['time'] == 0 and frames[i*2]['ng']


def test_change_directory_during_overlap_isolates_media(store, tmp_path):
    disk = tmp_path/'external'
    disk.mkdir()
    feed(store, {4:event(store), 9:event(store,disk)}, 15)
    assert not store.failed
    assert json.loads(store.replay(1))['batches'] == json.loads(store.replay(2))['batches']
    part, = (disk/'incidents').glob('*.rblk.zst')
    part.write_bytes(b'invalid')
    with pytest.raises(LookupError):
        store.replay(2)
    assert json.loads(store.replay(1))['frames'][4]['time'] == 0


def test_rollback_does_not_publish_incomplete_blocks(store, monkeypatch):
    first, second = event(store), event(store)
    write = store._write

    def partial(uid, name, data, location):
        if uid == first and name == 'replay.zst':
            raise OSError('write failure')
        return write(uid, name, data, location)

    monkeypatch.setattr(store, '_write', partial)
    feed(store, {4:first, 9:second}, 15)
    assert store.failed and len(list(store.root.glob('*.rblk.zst'))) == 1
    assert json.loads(store.replay(1)) == {'pending': False}
    assert len(json.loads(store.replay(2))['batches']) == 15


def test_legacy_replay_needs_no_shared_blocks(store):
    uid = event(store)
    payload = b'{"frames":[{"time":0}],"warmup":[],"batches":[]}'
    spec = store._write(uid, 'replay.zst', compress(payload))
    with store.connection() as db:
        db.execute('UPDATE incidents SET assets=? WHERE uid=?', (json.dumps({'replay.zst':spec}), uid))
    assert store.replay(1) == payload
