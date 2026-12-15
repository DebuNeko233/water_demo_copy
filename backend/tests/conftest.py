"""测试账号和审计记录均写入临时工位，不使用开发机的用户目录。"""
import pytest


@pytest.fixture(autouse=True)
def isolated_workstation(monkeypatch,tmp_path):
    monkeypatch.setenv('APP_DATA_DIR',str(tmp_path/'test-workstation'))
