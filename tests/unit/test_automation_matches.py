import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from tests.unit.test_score_automation_repository import event, insert_event
from volleycuts.scoring.repository import AutomationRepository
from volleycuts.scoring.service import ScoreAutomationService
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.web.clips import router_for_clips
from volleycuts.web.score_automation import score_automation_router


def repository(tmp_path, *, limit=10, duration=30):
    repo = AutomationRepository(initialize_database(tmp_path))
    repo.initialize()
    repo.configure(
        enabled=False, threshold=40, experimental=True, clip_limit=limit, duration=duration
    )
    match = repo.begin_match(label="Partida de teste")
    repo.configure(enabled=True, threshold=40, experimental=True)
    return repo, match


def candidate(repo, pts, *, confidence=0.9, stream="stream-a"):
    value = event(identifier=uuid4().hex, pts=pts, confidence=confidence, stream=stream)
    row = insert_event(repo.path, value, datetime.now(timezone.utc).isoformat())
    identifier = repo.ingest_event(row, 0)
    if identifier:
        repo.evaluate(identifier, threshold=40, duration=30)
    return identifier


def test_concurrent_claims_cannot_exceed_match_limit_and_slots_survive_restart(tmp_path):
    repo, match = repository(tmp_path)
    identifiers = [candidate(repo, 100 + n * 40) for n in range(14)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(repo.claim_for_submission, identifiers))
    assert sum(results) == 10
    fresh = AutomationRepository(repo.path)
    assert fresh.summary(match["id"])["reserved"] == 10
    rejected = [fresh.get(i) for i in identifiers if fresh.get(i)["state"] == "REJECTED"]
    assert len(rejected) == 4
    assert {c["error_category"] for c in rejected} == {"match_limit_reached"}


def test_higher_score_wins_available_overlapping_windows_before_submission(tmp_path):
    repo, match = repository(tmp_path)
    lower = candidate(repo, 100, confidence=0.6)
    higher = candidate(repo, 115, confidence=1.0)
    assert [r["candidate_id"] for r in repo.queueable()] == [higher, lower]
    assert repo.claim_for_submission(higher)
    assert not repo.claim_for_submission(lower)
    assert repo.get(lower)["error_category"] == "duplicate_window"
    assert repo.ranked_candidates(match["id"])[0]["candidate_id"] == higher


def test_accepted_early_clip_is_not_replaced_by_an_unknown_future_event(tmp_path):
    repo, _ = repository(tmp_path, limit=1)
    early = candidate(repo, 100, confidence=0.6)
    assert repo.claim_for_submission(early)
    repo.queued(early, "early-job")
    repo.finish(early, "SUCCEEDED")
    later = candidate(repo, 140, confidence=1)
    assert not repo.claim_for_submission(later)
    assert repo.get(early)["state"] == "SUCCEEDED"
    assert repo.get(later)["error_category"] == "match_limit_reached"


def test_end_match_is_idempotent_and_does_not_cancel_submitted_jobs(tmp_path):
    repo, match = repository(tmp_path, limit=2)
    sent = candidate(repo, 100)
    pending = candidate(repo, 150)
    assert repo.claim_for_submission(sent)
    repo.queued(sent, "existing-job")
    repo.end_match(match["id"])
    assert repo.get(sent)["state"] == "QUEUED"
    assert repo.get(pending)["state"] == "CANCELLED"
    assert not repo.config()["enabled"]
    next_match = repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    repo.end_match(match["id"])
    assert repo.match()["id"] == next_match["id"]
    assert repo.config()["enabled"]


def test_failed_submission_consumes_quota_but_queue_full_releases_it(tmp_path):
    repo, match = repository(tmp_path, limit=1)
    first = candidate(repo, 100)
    assert repo.claim_for_submission(first)
    repo.defer_candidate(first)
    assert repo.summary(match["id"])["reserved"] == 0
    with sqlite3.connect(repo.path) as db:
        db.execute("UPDATE score_automation_candidates SET next_attempt_at=NULL")
    assert repo.claim_for_submission(first)
    repo.finish(first, "FAILED", error="render_failed")
    assert repo.summary(match["id"]) == {
        "candidates": 1,
        "generated": 0,
        "rejected": 0,
        "errors": 1,
        "reserved": 1,
    }
    assert not repo.claim_for_submission(candidate(repo, 150))


def test_manual_match_binds_to_one_stream_and_settings_are_locked(tmp_path):
    repo, match = repository(tmp_path, duration=45, limit=3)
    first = candidate(repo, 100)
    assert repo.get(first)["before_seconds"] == 40
    assert repo.get(first)["after_seconds"] == 5
    assert candidate(repo, 150, stream="another-stream") is None
    service = ScoreAutomationService(
        SimpleNamespace(status=lambda: {"state": "CAPTURING", "stream_id": "another-stream"}),
        SimpleNamespace(status=lambda: {"state": "ANALYZING"}),
        None,
        repo,
    )
    assert service.status()["state"] == "MATCH_CHANGED"
    with pytest.raises(ValueError, match="match_settings_locked"):
        repo.configure(enabled=True, threshold=40, experimental=True, clip_limit=10)
    repo.configure(enabled=False, threshold=60, experimental=False)
    assert repo.match()["id"] == match["id"]


def test_match_creation_retry_does_not_reset_quota_or_open_another_match(tmp_path):
    repo, match = repository(tmp_path, limit=1)
    item = candidate(repo, 100)
    assert repo.claim_for_submission(item)
    again = repo.begin_match(identifier=match["id"])
    assert again["id"] == match["id"]
    assert repo.summary(match["id"])["reserved"] == 1
    with pytest.raises(ValueError, match="match_already_open"):
        repo.begin_match()


def test_restart_recovers_job_created_before_crash_without_new_render_request(tmp_path):
    repo, match = repository(tmp_path, limit=1)
    identifier = candidate(repo, 100)
    assert repo.claim_for_submission(identifier)

    class Local:
        jobs = SimpleNamespace(by_request_key=lambda key: {"id": "same-job"})

        async def get(self, job_id):
            assert job_id == "same-job"
            return {"state": "READY"}

        async def request_event(self, **kwargs):
            pytest.fail("restart must not render another MP4")

    async def exercise():
        service = ScoreAutomationService(None, None, Local(), repo)
        await service.start()
        try:
            deadline = asyncio.get_running_loop().time() + 3
            while repo.get(identifier)["state"] != "SUCCEEDED":
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(0.02)
            assert not repo.config()["enabled"]
            assert repo.match()["id"] == match["id"]
            assert repo.summary(match["id"])["reserved"] == 1
        finally:
            await service.close()

    asyncio.run(exercise())


def test_crash_before_job_creation_releases_slot_and_waits_for_explicit_resume(tmp_path):
    repo, match = repository(tmp_path, limit=1)
    identifier = candidate(repo, 100)
    assert repo.claim_for_submission(identifier)

    async def exercise():
        local = SimpleNamespace(jobs=SimpleNamespace(by_request_key=lambda key: None))
        service = ScoreAutomationService(None, None, local, repo)
        await service.start()
        await service.close()

    asyncio.run(exercise())
    assert not repo.config()["enabled"]
    assert repo.get(identifier)["state"] == "PENDING_QUEUE"
    assert repo.summary(match["id"])["reserved"] == 0


def test_panel_api_requires_match_validates_limits_and_never_starts_capture(tmp_path):
    repo = AutomationRepository(initialize_database(tmp_path))
    repo.initialize()
    capture = SimpleNamespace(
        store=SimpleNamespace(
            config=lambda: {"enabled": True, "consent": True, "buffer_seconds": 180}
        ),
        status=lambda: {"state": "CAPTURING"},
    )
    profile = SimpleNamespace(
        calibration="USER_CONFIGURED",
        regions=[SimpleNamespace(role="score_a"), SimpleNamespace(role="score_b")],
    )
    vision = SimpleNamespace(
        repo=SimpleNamespace(
            config=lambda: SimpleNamespace(enabled=True, profile_id="just-volleyball"),
            profile=lambda _: profile,
        ),
        status=lambda: {"state": "ANALYZING"},
    )
    service = ScoreAutomationService(capture, vision, None, repo)
    app = FastAPI()
    app.include_router(score_automation_router(service))
    with TestClient(app) as client:
        assert client.get("/api/v1/score-automation/status").json()["state"] == "DISABLED"
        body = {"enabled": True, "threshold": 60, "experimental": False}
        assert (
            client.put("/api/v1/score-automation/config", json=body).json()["detail"]
            == "match_required"
        )
        assert (
            client.put(
                "/api/v1/score-automation/config", json={**body, "clip_limit": 11}
            ).status_code
            == 422
        )
        identifier = uuid4().hex
        result = client.post(
            "/api/v1/score-automation/matches", json={"identifier": identifier, "label": "Final"}
        )
        assert result.json()["status"]["enabled"] is False
        assert (
            client.put("/api/v1/score-automation/config", json=body).json()["status"]["state"]
            == "ACTIVE"
        )
        experimental = client.put("/api/v1/score-automation/config", json={**body, "threshold": 40})
        assert experimental.status_code == 409 and "experimental" in experimental.json()["message"]
        assert (
            client.put("/api/v1/score-automation/config", json={**body, "enabled": False}).json()[
                "status"
            ]["state"]
            == "DISABLED"
        )
        closed = client.post(f"/api/v1/score-automation/matches/{identifier}/end", json={})
        assert closed.json()["match"]["state"] == "CLOSED"
        assert len(client.get("/api/v1/score-automation/matches").json()["matches"]) == 1


def test_library_match_filter_reaches_older_mp4_and_exposes_score_and_review(tmp_path):
    repo, match = repository(tmp_path)
    identifier = candidate(repo, 100)
    assert repo.claim_for_submission(identifier)
    clip_id = uuid4().hex
    repo.queued(identifier, clip_id)
    with sqlite3.connect(repo.path) as db:
        for n in range(202):
            current = clip_id if n == 0 else uuid4().hex
            db.execute(
                "INSERT INTO clips(id,request_key,broadcaster_id,requested_duration,origin,requested_at,state,storage_root,storage_limit) VALUES(?,?,?,?,?,?,?,'',5368709120)",
                (current, current, "source", 30, "LOCAL_CAPTURE", f"2026-12-03T{n:04}", "READY"),
            )
    app = FastAPI()
    app.include_router(router_for_clips(SimpleNamespace(repo=ClipRepository(repo.path))))
    with TestClient(app) as client:
        assert clip_id not in {row["id"] for row in client.get("/api/v1/clips").json()["clips"]}
        rows = client.get("/api/v1/clips", params={"match_id": match["id"]}).json()["clips"]
        assert [r["id"] for r in rows] == [clip_id]
        assert rows[0]["automation"]["match_label"] == "Partida de teste"
        assert rows[0]["automation"]["score"] == 58
        assert rows[0]["approval"] == "PENDING_REVIEW"
        assert "storage_root" not in rows[0]


def test_migration_preserves_v9_settings_candidates_and_existing_clip_records(tmp_path):
    path = tmp_path / "volleycuts.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE score_automation_config(id INTEGER PRIMARY KEY,enabled INTEGER,threshold INTEGER,experimental INTEGER);
            INSERT INTO score_automation_config VALUES(1,1,40,1);
            CREATE TABLE score_automation_candidates(candidate_id TEXT PRIMARY KEY,state TEXT,job_id TEXT);
            INSERT INTO score_automation_candidates VALUES('old','SUCCEEDED','old-mp4');
            CREATE TABLE local_render_jobs(id TEXT PRIMARY KEY);
            CREATE TABLE clips(id TEXT PRIMARY KEY,state TEXT,approval TEXT);
            INSERT INTO clips VALUES('old-mp4','READY','APPROVED');
            PRAGMA user_version=9;
        """)
    initialize_database(tmp_path)
    initialize_database(tmp_path)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (16,)
        assert db.execute(
            "SELECT enabled,threshold,experimental,clip_limit FROM score_automation_config"
        ).fetchone() == (1, 40, 1, 10)
        assert db.execute(
            "SELECT state,job_id,match_id,slot_reserved FROM score_automation_candidates"
        ).fetchone() == ("SUCCEEDED", "old-mp4", None, 0)
        assert db.execute("SELECT id,state,approval FROM clips").fetchone() == (
            "old-mp4",
            "READY",
            "APPROVED",
        )
