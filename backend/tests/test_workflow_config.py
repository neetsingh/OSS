"""Characterize the shared workflow connection policy."""

from pathlib import Path
from unittest.mock import Mock

from backend.core import config, session
from backend.orders import activation_stub as simulator, orchestrator, relay


def test_workflow_connections_use_oss_db_settings(monkeypatch):
    for name, value in {
        "OSS_DB_HOST": "db", "OSS_DB_PORT": "5432", "OSS_DB_USER": "user", "OSS_DB_PASSWORD": "password",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("OSS_DB_NAME", raising=False)
    connect = Mock()
    monkeypatch.setattr(session, "session_for", connect)

    for module in (orchestrator, relay, simulator):
        module.connect()

    assert connect.call_count == 3
    for call in connect.call_args_list:
        url = call.args[0]
        assert (url.host, url.port, url.username, url.password, url.database) == (
            "db", 5432, "user", "password", "oss",
        )


def test_dotenv_loads_project_env(monkeypatch):
    load = Mock()
    monkeypatch.setattr(config, "load_dotenv", load)
    config.load_workflow_environment()
    assert load.call_count == 1
    assert load.call_args.args[0] == Path(config.__file__).resolve().parents[2] / ".env"
