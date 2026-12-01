from dataclasses import replace

from fastapi.testclient import TestClient

from volleycuts.core.config import load_settings
from volleycuts.web.app import create_app


class OfflineAuth:
    state = "disconnected"

    async def start(self):
        pass

    async def close(self):
        pass


def test_dependency_diagnostic_is_local_and_sanitized(tmp_path, monkeypatch):
    from volleycuts.capture import dependencies

    monkeypatch.setattr(dependencies.shutil, "which", lambda _: None)
    monkeypatch.setattr(dependencies, "_inspect", lambda *_: {"available": False, "version": None})
    settings = replace(load_settings({}), data_dir=tmp_path, log_dir=tmp_path / "logs")
    with TestClient(
        create_app(settings, auth_session=OfflineAuth()), base_url="http://127.0.0.1:8000"
    ) as client:
        result = client.get("/api/v1/capture/dependencies")
        assert result.status_code == 200
        assert not any(entry["available"] for entry in result.json()["dependencies"].values())
        assert result.headers["cache-control"] == "no-store"
        assert (
            client.get("/api/v1/capture/dependencies", headers={"Host": "evil.invalid"}).status_code
            == 403
        )


def test_capture_controls_are_local_consent_gated_and_hide_paths(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path, log_dir=tmp_path / "logs")
    private_directory = tmp_path / "private-capture-location"
    with TestClient(
        create_app(settings, auth_session=OfflineAuth()), base_url="http://127.0.0.1:8000"
    ) as client:
        config = client.get("/api/v1/capture/config")
        assert config.status_code == 200
        assert config.json()["config"]["enabled"] is False
        assert "directory" not in config.json()["config"]

        headers = {"Origin": "http://127.0.0.1:8000"}
        invalid = client.put(
            "/api/v1/capture/config",
            headers=headers,
            json={"enabled": True, "consent": False},
        )
        assert invalid.status_code == 400

        saved = client.put(
            "/api/v1/capture/config",
            headers=headers,
            json={
                "enabled": True,
                "consent": True,
                "directory": str(private_directory),
                "min_free_bytes": 0,
            },
        )
        assert saved.status_code == 200
        assert str(private_directory) not in saved.text
        assert str(private_directory) not in client.get("/api/v1/capture/config").text
        assert client.get("/api/v1/capture/status").status_code == 200
        buffer = client.get("/api/v1/capture/buffer")
        assert buffer.status_code == 200
        assert buffer.json()["duration_seconds"] == 0
        assert buffer.json()["retention_state"] == "WITHIN_LIMITS"
        assert str(private_directory) not in buffer.text
        assert client.get("/api/v1/capture/segments").json() == {"segments": []}
        assert client.post("/api/v1/capture/start", headers=headers, json={}).status_code == 409
        assert client.post("/api/v1/capture/stop", headers=headers, json={}).status_code == 200
        assert client.put("/api/v1/capture/config", json={"enabled": True}).status_code == 403
