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


def test_local_clip_api_is_local_and_hides_internal_fields(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path, log_dir=tmp_path / "logs")
    app = create_app(settings, auth_session=OfflineAuth())
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        headers = {"Origin": "http://127.0.0.1:8000"}
        assert client.get("/api/v1/capture/jobs").json() == {"jobs": []}
        body = {"request_key": "safe-request", "duration": 30}
        assert client.post("/api/v1/capture/clips", json=body).status_code == 403
        assert (
            client.post(
                "/api/v1/capture/clips", headers={"Origin": "https://evil.invalid"}, json=body
            ).status_code
            == 403
        )
        result = client.post("/api/v1/capture/clips", headers=headers, json=body)
        assert result.status_code == 400
        assert result.json() == {"detail": "media_unavailable"}
        job = app.state.local_clips.jobs.enqueue(
            request_key="private-job-key",
            mode="LAST_SECONDS",
            state="RENDERING",
            reservation_token="fictitious-private-reservation",
            window={
                "broadcaster_id": "synthetic",
                "stream_id": "synthetic",
                "epoch": "a" * 32,
                "timeline_group": "test-group",
                "start_pts": 1.0,
                "end_pts": 6.0,
                "event_pts": None,
                "segments": [{"id": 1}],
            },
        )
        result = client.get(f"/api/v1/capture/jobs/{job['id']}")
        assert result.status_code == 200
        for private in ("fictitious-private-reservation", "private-job-key", str(tmp_path)):
            assert private not in result.text
            assert private not in client.get("/api/v1/capture/jobs").text
        assert (
            client.get("/api/v1/capture/jobs", headers={"Host": "evil.invalid"}).status_code == 403
        )
        assert (
            client.post(
                f"/api/v1/capture/jobs/{job['id']}/cancel", headers=headers, json={}
            ).status_code
            == 200
        )
