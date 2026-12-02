from dataclasses import replace

from fastapi.testclient import TestClient

from tests.integration.test_capture_http import OfflineAuth
from volleycuts.core.config import load_settings
from volleycuts.vision.models import initial_profiles
from volleycuts.web.app import create_app


def test_vision_api_is_local_and_rejects_paths_and_unconfigured_frames(tmp_path, caplog):
    settings = replace(load_settings({}), data_dir=tmp_path, log_dir=tmp_path / "logs")
    app = create_app(settings, auth_session=OfflineAuth())
    headers = {"Origin": "http://127.0.0.1:8000"}
    secret = "fictitious-token-never-used"
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/v1/vision/status").json()["state"] == "DISABLED"
        assert client.get("/api/v1/vision/events").json() == {"events": []}
        profiles = client.get("/api/v1/vision/profiles").json()["profiles"]
        game = next(p for p in profiles if p["id"] == "just-volleyball")
        assert game["regions"] == [] and game["calibration"] == "UNCALIBRATED"
        assert client.post("/api/v1/vision/start", json={}).status_code == 403
        assert (
            client.get("/api/v1/vision/status", headers={"Host": "evil.invalid"}).status_code == 403
        )
        assert (
            client.post(
                "/api/v1/vision/stop", headers={"Origin": "https://evil.invalid"}, json={}
            ).status_code
            == 403
        )
        result = client.put(
            "/api/v1/vision/config", headers=headers, json={"source_path": str(tmp_path / secret)}
        )
        assert result.status_code == 422 and secret not in result.text
        assert (
            client.put("/api/v1/vision/config", headers=headers, json={"fps": 100}).status_code
            == 422
        )
        result = client.get("/api/v1/vision/preview", params={"path": str(tmp_path / secret)})
        assert result.status_code == 409
        assert secret not in result.text and str(tmp_path) not in result.text
        result = client.post(
            "/api/v1/vision/calibrate",
            headers=headers,
            json={
                "frame_id": "a" * 32,
                "profile": initial_profiles()[1].model_dump(),
                "save": True,
            },
        )
        assert result.status_code == 409 and result.json()["detail"] == "preview_expired"
        app.state.vision.dependencies = lambda: {"test": {"available": True}}
        result = client.post("/api/v1/vision/start", headers=headers, json={})
        assert result.status_code == 409 and result.json()["detail"] == "profile_uncalibrated"
        assert client.post("/api/v1/vision/stop", headers=headers, json={}).status_code == 200
        assert client.get("/api/v1/vision/config").headers["cache-control"] == "no-store"
    assert secret not in caplog.text


def test_missing_optional_engines_do_not_prevent_startup(tmp_path, monkeypatch):
    import builtins

    original = builtins.__import__

    def unavailable(name, *args, **kwargs):
        if name.split(".")[0] in {"cv2", "numpy", "tesserocr"}:
            raise ImportError("fictitious native dependency unavailable")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", unavailable)
    settings = replace(load_settings({}), data_dir=tmp_path, log_dir=tmp_path / "logs")
    with TestClient(
        create_app(settings, auth_session=OfflineAuth()), base_url="http://127.0.0.1:8000"
    ) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/v1/vision/status").json()["state"] == "DISABLED"
