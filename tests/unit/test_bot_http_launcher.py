from dataclasses import replace
from pathlib import Path
import runpy
import pytest

from fastapi.testclient import TestClient

from volleycuts.core.config import load_settings
from volleycuts.web.app import create_app


def test_bot_http_default_stopped_prerequisites_origin_and_advanced_guard(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/v1/bot/status").json()["state"] == "STOPPED"
        assert client.post("/api/v1/bot/start", json={}).status_code == 403
        response = client.post(
            "/api/v1/bot/start",
            json={"confirm_capture": True},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert response.status_code == 409 and "Twitch" in response.json()["message"]
        assert app.state.capture.state == "DISABLED"
        for asset in ("bot.js", "bot.css"):
            assert client.get("/static/" + asset).status_code == 200
        app.state.bot.requested = True
        assert client.get("/api/v1/score-automation/status").json()["managed_by_bot"] is True
        assert (
            client.post(
                "/api/v1/capture/stop", json={}, headers={"Origin": "http://127.0.0.1:8000"}
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/api/v1/bot/stop", json={}, headers={"Origin": "http://127.0.0.1:8000"}
            ).json()["state"]
            == "STOPPED"
        )
        preferences = client.put(
            "/api/v1/bot/preferences",
            json={"window_minutes": 10, "window_limit": 4},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert preferences.json()["config"] == {"window_minutes": 10, "window_limit": 4}
        assert (
            client.put(
                "/api/v1/bot/preferences",
                json={"window_limit": 11},
                headers={"Origin": "http://127.0.0.1:8000"},
            ).status_code
            == 422
        )


def test_windowless_launcher_uses_stable_data_and_does_not_copy_credentials(tmp_path):
    root = Path(__file__).resolve().parents[2]
    module = runpy.run_path(str(root / "scripts/launch_windows.py"))
    config = module["launcher_settings"](root, {"LOCALAPPDATA": str(tmp_path)})
    assert config.data_dir == tmp_path / "VolleyCuts/app/data"
    assert config.host == "127.0.0.1"
    assert not config.data_dir.exists(), (
        "planning launch settings must not create or read user data"
    )
    alternate = module["launcher_settings"](
        root, {"LOCALAPPDATA": str(tmp_path), "VOLLEYCUTS_DATA_DIR": str(tmp_path / "chosen")}
    )
    assert alternate.data_dir == tmp_path / "chosen"


def test_existing_instance_probe_uses_only_loopback_bot_status(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    module = runpy.run_path(str(root / "scripts/launch_windows.py"))
    calls = []

    class Connection:
        def __init__(self, host, port, **kwargs):
            calls.append((host, port))

        def request(self, method, path):
            calls.append((method, path))

        def getresponse(self):
            return type("Response", (), {"status": 200, "read": lambda self, n: b"{}"})()

        def close(self):
            calls.append("closed")

    monkeypatch.setattr("http.client.HTTPConnection", Connection)
    assert module["existing_bot"](8094)
    assert calls == [("127.0.0.1", 8094), ("GET", "/api/v1/bot/status"), "closed"]


def test_windows_bootstrap_spawns_hidden_console_backend_not_pythonw_workers(tmp_path, monkeypatch):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    module = runpy.run_path(str(root / "scripts/launch_windows.py"))
    namespace = module["main"].__globals__
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("VOLLEYCUTS_PORT", "8095")
    monkeypatch.delenv("VOLLEYCUTS_DATA_DIR", raising=False)
    monkeypatch.delenv("VOLLEYCUTS_LOG_DIR", raising=False)
    probes = iter([False, True])
    namespace["existing_bot"] = lambda _: next(probes)

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def connect_ex(self, target):
            return 1

    monkeypatch.setattr("socket.socket", Socket)
    calls = []
    opened = []

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return type("Process", (), {"poll": lambda _: None})()

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    interpreter_dir = tmp_path / "Scripts"
    interpreter_dir.mkdir()
    (interpreter_dir / "python.exe").write_bytes(b"fixture; never executed")
    monkeypatch.setattr(sys, "executable", str(interpreter_dir / "pythonw.exe"))
    namespace["message"] = lambda _: pytest.fail("launcher unexpectedly failed")
    module["main"]()
    assert Path(calls[0][0][0]).name == "python.exe"
    assert calls[0][0][1:] == ["-B", "-m", "volleycuts"]
    assert calls[0][1]["stdout"] == subprocess.DEVNULL
    assert calls[0][1]["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert calls[0][1]["env"]["VOLLEYCUTS_DATA_DIR"] == str(tmp_path / "VolleyCuts/app/data")
    assert opened == ["http://127.0.0.1:8095/#bot"]
