"""账户持久化、会话与旧入口隔离。"""
import pytest
from fastapi.testclient import TestClient
from zhuru_wave_backend.main import create_app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv('APP_DATA_DIR', str(tmp_path))
    with TestClient(create_app()) as c:
        yield c


def test_credentials_survive_restart_without_session_or_legacy_routes(client):
    assert client.post('/api/users/setup',json={'password':'Persist#123'}).status_code==200
    with TestClient(create_app()) as other:
        assert other.post('/api/video/next',json={'session_id':'wave-old'}).status_code in (401,403)
        assert other.post('/api/users/login',json={'username':'admin','password':'Persist#123'}).status_code==200
        for path in ('/api/video/open','/api/detection/start','/api/stations/profile','/api/users/settings'):
            assert other.post(path,json={}).status_code==404


def test_wrong_password_rate_limited_on_local_device(client):
    client.post('/api/users/setup', json={'password': 'Another#9384'})
    for i in range(4):
        assert client.post('/api/users/login', json={'username':'admin',
            'password': 'incorrect#12',
        }).status_code == 401
    assert client.post('/api/users/login', json={'username':'admin',
        'password': 'incorrect#12',
    }).status_code == 429
    assert client.post('/api/users/login', json={'username':'admin',
        'password': 'Another#9384',
    }).status_code == 429
