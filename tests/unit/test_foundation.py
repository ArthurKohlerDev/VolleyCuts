import json
import logging
import sqlite3
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from volleycuts.core.config import load_settings
from volleycuts.core.logging import JsonFormatter
from volleycuts.storage.database import initialize_database
from volleycuts.web.app import create_app


def test_defaults_and_version():
    settings = load_settings({})
    assert (settings.name, settings.version, settings.host, settings.port) == (
        "VolleyCuts",
        "0.6.0",
        "127.0.0.1",
        8000,
    )


@pytest.mark.parametrize(
    "key,value",
    [
        ("VOLLEYCUTS_PORT", "0"),
        ("VOLLEYCUTS_PORT", "no"),
        ("VOLLEYCUTS_HOST", "0.0.0.0"),
        ("VOLLEYCUTS_HOST", "localhost"),
        ("VOLLEYCUTS_ENVIRONMENT", "invalid"),
        ("VOLLEYCUTS_LOG_LEVEL", "invalid"),
        ("VOLLEYCUTS_DATA_DIR", ""),
        ("VOLLEYCUTS_NAME", " "),
    ],
)
def test_invalid_settings(key, value):
    with pytest.raises(ValueError):
        load_settings({key: value})


def test_environment_isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("VOLLEYCUTS_PORT", "1234")
    settings = load_settings({"VOLLEYCUTS_DATA_DIR": str(tmp_path)})
    assert settings.port == 8000
    assert settings.data_dir == tmp_path


def test_database_initialization_is_idempotent(tmp_path):
    path = initialize_database(tmp_path / "data")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE example (value TEXT)")
        db.execute("INSERT INTO example VALUES ('preserved')")
        db.execute("PRAGMA user_version = 11")
    assert initialize_database(path.parent) == path
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT value FROM example").fetchone() == ("preserved",)
        assert db.execute("PRAGMA user_version").fetchone() == (13,)


def test_api_startup_and_endpoints(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/health").json() == {"status": "ok"}
        assert client.get("/api/v1/version").json() == {"version": "0.6.0"}
        assert client.get("/missing").status_code == 404
    assert (settings.data_dir / "volleycuts.sqlite3").exists()
    assert (settings.log_dir / "volleycuts.log").exists()


def test_startup_error_is_explicit(tmp_path):
    file = tmp_path / "not-a-directory"
    file.write_text("x")
    settings = replace(load_settings({}), data_dir=file, log_dir=tmp_path / "logs")
    with (
        pytest.raises(RuntimeError, match="Application startup failed"),
        TestClient(create_app(settings)),
    ):
        pass


def test_unexpected_error_does_not_expose_details(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings)

    @app.get("/failure")
    def failure():
        raise RuntimeError("private detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/failure")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "private detail" not in (settings.log_dir / "volleycuts.log").read_text()


def test_log_format_and_redaction():
    record = logging.LogRecord("volleycuts.test", logging.ERROR, "", 1, "token=abc", (), None)
    data = json.loads(JsonFormatter().format(record))
    assert data["message"] == "[REDACTED]"
    assert data["level"] == "ERROR"
    assert data["module"] == "volleycuts"
    assert data["timestamp"]
