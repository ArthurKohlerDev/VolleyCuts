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
