"""单工位认证、多账号、旧版本升级和发行模式隔离。"""
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest
from zhuru_wave_backend.development import development_app
from zhuru_wave_backend.main import create_app
from zhuru_wave_backend.services.user_access import LocalUserAccess


from account_client import sign_in


def add(c, key, name, role, password='account-test-01'):
    return c.post('/api/users/accounts/create',json=dict(
        admin_token=key, username=name, role=role, password=password))


def login(c, name, password='account-test-01'):
    return c.post('/api/users/login',json=dict(username=name,password=password))


def users(c, key):
    result = c.post('/api/users/accounts',json=dict(admin_token=key))
    assert result.status_code==200
    assert 'password' not in result.text and 'salt' not in result.text
    return {row['username']:row for row in result.json()}


def remove(c, key, row):
    return c.post('/api/users/accounts/delete',json=dict(
        admin_token=key, username=row['username'], id=row['id']))


def test_requires_session_even_for_other_client_of_same_server():
    with TestClient(create_app()) as c:
        assert c.get('/api/users/status').json()=={'admin_configured':False}
        assert c.post('/api/users/login',json={'password':'password-only'}).status_code==422
        assert c.post('/api/users/setup',json={'password':'sample-admin','role':'operator'}).status_code==422
        key=sign_in(c)
        c.cookies.clear()
        for method,path in [('GET','video/source'),('GET','waveform/profile'),('POST','waveform/open'),
                            ('POST','video/next'),('POST','video/detection/start'),
                            ('POST','video/detection/stop'),('POST','users/accounts'),
                            ('POST','incidents/list'),('POST','users/operations'),('POST','recordings/list')]:
            r=c.request(method,'/api/'+path)
            assert r.status_code==403 and r.json()['detail']=='LOGIN_REQUIRED'
        c.headers['x-account-token']=key
        assert c.get('/api/video/source').status_code==200
        assert c.post('/api/users/logout',json={'admin_token':key}).status_code==200
        assert c.get('/api/video/source').status_code==403


@pytest.mark.parametrize('role',['operator','supervisor'])
def test_accounts_have_one_role_and_no_admin_rights(role):
    with TestClient(create_app()) as c:
        dev=sign_in(c)
        assert add(c,dev,'Alice',role).status_code==200
        assert add(c,dev,'ALICE','developer').status_code==409
        assert add(c,dev,'Other',['operator','developer']).status_code==422
        assert add(c,dev,'bad/name','developer').status_code==422
        who=login(c,'alice').json()
        key=who['admin_token']
        assert who['role']==role and 'settings' not in who
        assert c.get('/api/waveform/profile').status_code==200
        assert add(c,key,'eve','developer').status_code==403
        assert c.post('/api/users/accounts',json={'admin_token':key}).status_code==403
        assert c.post('/api/users/accounts/delete',json={'admin_token':key}).status_code==403
        assert c.post('/api/users/developer/check',json={'admin_token':dev}).status_code==403
        for path in ('users/operations','incidents/list'):
            assert c.post('/api/'+path,json={'admin_token':key}).status_code==(200 if role=='supervisor' else 403)
        for action in ('start', 'stop'):
            assert c.post('/api/video/detection/'+action, json={'session_id':'wave-missing'}).status_code==409
        for options in (dict(detecting=False), dict(detecting=True, start_time_s=1)):
            assert c.post('/api/waveform/open', json=options).status_code==403
        assert c.post('/api/users/logout',json={'admin_token':key}).status_code==200
        assert c.get('/api/waveform/profile').status_code==403


def test_create_delete_recreate_and_retained_audit():
    with TestClient(create_app()) as c:
        key=sign_in(c)
        assert add(c,key,'技术员','developer').status_code==200
        key=login(c,'技术员').json()['admin_token']
        assert add(c,key,'op1','operator').status_code==200
        table=users(c,key)
        for name in ('admin','技术员'):
            assert table[name]['protected']
            assert remove(c,key,table[name]).status_code==409
        old=table['op1']
        login(c,'op1')
        key=login(c,'技术员').json()['admin_token']
        assert remove(c,key,old).status_code==200
        assert login(c,'op1').status_code==401
        assert add(c,key,'op1','supervisor').status_code==200
        assert remove(c,key,old).status_code==409
        assert users(c,key)['op1']['id']!=old['id']
        rows=c.post('/api/users/operations',json=dict(admin_token=key)).json()['rows']
        assert any(r['account_id']==old['id'] and r['username']=='op1' for r in rows)
        assert any(r['action']=='删除账号 · op1' and r['username']=='技术员' for r in rows)
        assert key not in str(rows) and 'account-test-01' not in str(rows)
    with TestClient(create_app()) as c:
        assert login(c,'op1').json()['role']=='supervisor'


def test_migrate_v1_without_changing_password_or_losing_operations(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_DATA_DIR',str(tmp_path))
    path=tmp_path/'users'/'admin.json'
    access=LocalUserAccess(path)
    path.parent.mkdir()
    def legacy(password):
        data=access._credential(password,'developer')
        return {k:data[k] for k in ('salt','password_hash')}
    record=dict(version=1, **legacy('migration-dev'),supervisor=legacy('migration-sup'),
                settings={'sector_count':16})
    path.write_text(json.dumps(record))
    db=sqlite3.connect(path.parent/'operations.sqlite3')
    db.execute('CREATE TABLE operations(id INTEGER PRIMARY KEY, at TEXT, role TEXT, action TEXT, status INTEGER)')
    db.execute("INSERT INTO operations VALUES(1,'2026-01-01','operator','开启检测',200)")
    db.commit()
    db.close()
    with TestClient(create_app()) as c:
        session=login(c,'admin','migration-dev').json()
        assert 'settings' not in session
        assert set(users(c,session['admin_token']))=={'admin','supervisor'}
        sup=login(c,'supervisor','migration-sup').json()
        assert sup['role']=='supervisor'
        rows=c.post('/api/users/operations',json={'admin_token':sup['admin_token']}).json()['rows']
        assert rows[-1]['id']==1 and rows[-1]['username'] is None
        assert 'migration-dev' not in path.read_text()


def test_dev_key_is_rotated_and_never_accepted_in_release(tmp_path,monkeypatch):
    with TestClient(development_app(tmp_path)) as c:
        secret=(tmp_path/'.zv-dev-login').read_text()
        assert c.post('/api/users/dev-login',json={'key':'0'*64}).status_code==403
        session=c.post('/api/users/dev-login',json={'key':secret}).json()
        assert session['username']=='admin' and session['role']=='developer'
        key=session['admin_token']
        c.headers['x-account-token']=key
        assert c.post('/api/users/password',json=dict(admin_token=key,password='new-dev-pass')).status_code==200
    with TestClient(development_app(tmp_path)) as c:
        assert c.post('/api/users/dev-login',json={'key':secret}).status_code==403
    monkeypatch.setenv('APP_SESSION_TOKEN','release')
    with pytest.raises(RuntimeError):
        development_app(tmp_path)
    with TestClient(create_app(),headers={'x-session-token':'release'}) as c:
        assert c.post('/api/users/dev-login',json={'key':secret}).status_code==403
        assert c.get('/api/waveform/profile').status_code==403
        assert login(c,'admin','new-dev-pass').json()['role']=='developer'


def test_failed_account_write_rolls_back(monkeypatch):
    with TestClient(create_app()) as c:
        dev=sign_in(c)
        def fail():
            raise OSError('disk')
        monkeypatch.setattr(c.app.state.user_access,'_persist',fail)
        assert add(c,dev,'pending','operator').status_code==503
        assert 'pending' not in users(c,dev)
