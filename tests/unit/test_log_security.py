import json
import logging
import sys
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from volleycuts.core.config import load_settings
from volleycuts.core.logging import JsonFormatter
from volleycuts.web.app import create_app


@pytest.mark.parametrize(
    "message",
    [
        "access_token=fake-access-token",
        "refresh_token=fake-refresh-token",
        "client_secret=fake-client-secret",
        "Authorization: Bearer fake-bearer-token",
        "password=fake-password senha=fake-senha",
        '{"access_token":"fake-json-token", "client_secret":"fake-json-secret"}',
        "https://example.invalid/?access_token=fake-url-token&password=fake-url-password",
        "exception: fake-exception-secret",
    ],
)
def test_untrusted_messages_are_not_logged(message):
    record = logging.LogRecord("volleycuts.web", logging.ERROR, "", 0, message, (), None)
    result = json.loads(JsonFormatter().format(record))
    assert result["message"] == "[REDACTED]"
    assert "fake-" not in json.dumps(result)


def test_interpolated_arguments_and_exception_are_not_logged():
    try:
        raise ValueError("fake-exception-secret")
    except ValueError:
        record = logging.LogRecord(
            "volleycuts.web",
            logging.ERROR,
            "",
            0,
            "password %s",
            ("fake-password",),
            sys.exc_info(),
        )
    result = JsonFormatter().format(record)
    assert "fake-" not in result
    assert json.loads(result)["message"] == "[REDACTED]"


def test_approved_message_is_preserved():
    record = logging.LogRecord(
        "volleycuts.web", logging.INFO, "", 0, "Application started", (), None
    )
    assert json.loads(JsonFormatter().format(record))["message"] == "Application started"


def test_http_exception_does_not_escape_asgi_or_reveal_secret(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings)

    @app.get("/failure")
    def failure():
        raise RuntimeError("fake-exception-secret")

    # Default TestClient re-raises exceptions that escape the ASGI application.
    with TestClient(app) as client:
        response = client.get("/failure")
    assert response.status_code == 500
    assert "fake-exception-secret" not in response.text
    assert "fake-exception-secret" not in (settings.log_dir / "volleycuts.log").read_text()


def test_startup_exception_is_sanitized(tmp_path, monkeypatch):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")

    def fail(_):
        raise OSError("fake-startup-secret")

    monkeypatch.setattr("volleycuts.web.app.initialize_database", fail)
    with pytest.raises(RuntimeError, match="^Application startup failed$") as error:
        with TestClient(create_app(settings)):
            pass
    assert error.value.__suppress_context__
    assert "fake-startup-secret" not in (settings.log_dir / "volleycuts.log").read_text()


def test_entrypoint_does_not_print_exception_details(monkeypatch, capsys):
    from volleycuts.__main__ import main

    def fail(*args, **kwargs):
        raise ValueError("fake-config-secret")

    monkeypatch.setattr("volleycuts.__main__.load_settings", fail)
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "Application failed to start or run"
    assert "fake-config-secret" not in captured.err + captured.out
