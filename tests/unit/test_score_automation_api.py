from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from volleycuts.scoring.repository import AutomationRepository
from volleycuts.scoring.service import ScoreAutomationService
from volleycuts.storage.database import initialize_database
from volleycuts.web.score_automation import score_automation_router


def test_local_api_reports_state_and_requires_explicit_safe_activation(tmp_path):
    database = initialize_database(tmp_path)
    repository = AutomationRepository(database)
    repository.initialize()

    class CaptureStub:
        class Store:
            @staticmethod
            def config():
                return {"enabled": False, "consent": False, "buffer_seconds": 60}

        store = Store()

        @staticmethod
        def status():
            return {"state": "WAITING_STREAM", "error": None}

    class VisionStub:
        class Repository:
            @staticmethod
            def config():
                return SimpleNamespace(enabled=False, profile_id="just-volleyball")

            @staticmethod
            def profile(_profile_id):
                return None

        repo = Repository()

        @staticmethod
        def status():
            return {"state": "DISABLED"}

    service = ScoreAutomationService(CaptureStub(), VisionStub(), None, repository)
    app = FastAPI()
    app.include_router(score_automation_router(service))

    with TestClient(app) as client:
        status = client.get("/api/v1/score-automation/status")
        candidates = client.get("/api/v1/score-automation/candidates?limit=20")
        rejected_enable = client.put(
            "/api/v1/score-automation/config",
            json={"enabled": True, "threshold": 40, "experimental": False},
        )
        disabled_config = client.put(
            "/api/v1/score-automation/config",
            json={"enabled": False, "threshold": 40, "experimental": False},
        )

    assert status.status_code == 200
    assert status.json()["enabled"] is False
    assert status.json()["state"] == "DISABLED"
    assert candidates.json() == {"candidates": []}
    assert rejected_enable.status_code == 409
    assert rejected_enable.json()["detail"] == "experimental_threshold_requires_explicit_enable"
    assert "experimental" in rejected_enable.json()["message"]
    assert disabled_config.status_code == 200
    assert disabled_config.json()["config"]["enabled"] is False
