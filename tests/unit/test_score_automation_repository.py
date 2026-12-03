"""Persistent event cursor, grouping, scoring and disabled-by-default controls."""

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from volleycuts.scoring.repository import AutomationRepository
from volleycuts.scoring.service import ScoreAutomationService
from volleycuts.capture.rendering import RenderError
from volleycuts.storage.database import initialize_database
from volleycuts.vision.models import VisualEvent


def event(*, identifier, pts, epoch="epoch-a", stream="stream-a", confidence=0.9):
    return VisualEvent(
        id=identifier,
        type="SCORE_CHANGED",
        broadcaster_id="broadcaster",
        stream_id=stream,
        epoch=epoch,
        timeline_group="group-a",
        pts=pts,
        confidence=confidence,
        source="vision.score",
        detector_version="vision-1.0",
        evidence={"previous": [3, 0], "current": [3, 1], "change_kind": "INCREMENT"},
    )


def insert_event(db_path, value, created_at):
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO vision_events VALUES(?,?,?,?,?,?)",
            (
                value.id,
                value.model_dump_json(),
                created_at,
                value.pts,
                value.stream_id,
                value.epoch,
            ),
        )
    return {"event_id": value.id, "event_json": value.model_dump_json(), "created_at": created_at}


def test_schema_is_forward_migrated_and_automation_starts_disabled(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    assert sqlite3.connect(database).execute("PRAGMA user_version").fetchone() == (10,)
    config = repo.config()
    assert config["enabled"] is False
    assert config["threshold"] == 60
    assert config["group_quiet_seconds"] == 10
    assert repo.list() == []


def test_activation_cursor_skips_events_before_explicit_enable(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    stamp = datetime.now(timezone.utc).isoformat()
    old = insert_event(database, event(identifier="old-event", pts=10), stamp)
    repo.begin_match()
    config = repo.configure(enabled=True, threshold=40, experimental=True)
    assert config["enabled"] and config["experimental"]
    new_stamp = (datetime.fromisoformat(stamp) + timedelta(milliseconds=1)).isoformat()
    new = insert_event(database, event(identifier="new-event", pts=20), new_stamp)
    assert repo.events_after(repo.cursor()) == [new]
    assert repo.cursor() == (old["created_at"], old["event_id"])


def test_groups_deduplicates_and_persists_only_within_same_pts_context(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    stamp = datetime.now(timezone.utc)
    rows = [
        insert_event(database, event(identifier="event-a", pts=10), stamp.isoformat()),
        insert_event(
            database,
            event(identifier="event-b", pts=18),
            (stamp + timedelta(milliseconds=1)).isoformat(),
        ),
        insert_event(
            database,
            event(identifier="event-c", pts=19, epoch="epoch-b"),
            (stamp + timedelta(milliseconds=2)).isoformat(),
        ),
        insert_event(
            database,
            event(identifier="event-d", pts=31),
            (stamp + timedelta(milliseconds=3)).isoformat(),
        ),
    ]
    groups = [repo.ingest_event(row, 10) for row in rows]
    assert groups == ["event-a", "event-a", "event-c", "event-d"]
    assert repo.ingest_event(rows[1], 10) == "event-a"
    assert len(repo.candidate_events("event-a")) == 2
    assert repo.cursor() == (rows[-1]["created_at"], rows[-1]["event_id"])
    assert len(repo.grouping()) == 3
    evaluated = repo.evaluate("event-a", threshold=40, duration=30)
    assert evaluated["state"] == "PENDING_QUEUE"
    assert evaluated["score"] == 58
    assert evaluated["classification"] == "regular"
    reasons = json.loads(evaluated["reasons_json"])
    assert "confirmacao_temporal:+30" in reasons
    assert "confianca_ocr:+18" in reasons
    assert "estabilidade_antes:indisponivel_sem_bonus" in reasons
    assert [json.loads(v)["pts"] for v in repo.candidate_events("event-a")] == [10, 18]


def test_overlapping_windows_are_suppressed_only_within_the_same_timeline(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    stamp = datetime.now(timezone.utc)
    first = insert_event(database, event(identifier="first-window", pts=20), stamp.isoformat())
    first_id = repo.ingest_event(first, 10)
    assert repo.evaluate(first_id, threshold=40, duration=30)["state"] == "PENDING_QUEUE"
    assert repo.claim_for_submission(first_id)

    second = insert_event(
        database,
        event(identifier="overlapping-window", pts=35),
        (stamp + timedelta(milliseconds=1)).isoformat(),
    )
    second_id = repo.ingest_event(second, 10)
    repo.evaluate(second_id, threshold=40, duration=30)
    assert not repo.claim_for_submission(second_id)
    suppressed = repo.get(second_id)
    assert suppressed["state"] == "REJECTED"
    assert suppressed["error_category"] == "duplicate_window"
    assert repo.get(first_id)["slot_reserved"] == 1

    other_epoch = insert_event(
        database,
        event(identifier="other-epoch-window", pts=35, epoch="epoch-b"),
        (stamp + timedelta(milliseconds=2)).isoformat(),
    )
    other_id = repo.ingest_event(other_epoch, 10)
    assert repo.evaluate(other_id, threshold=40, duration=30)["state"] == "PENDING_QUEUE"


def test_disabled_automation_does_not_ingest_or_advance_past_old_events(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    row = insert_event(
        database,
        event(identifier="disabled-event", pts=10),
        datetime.now(timezone.utc).isoformat(),
    )
    assert repo.ingest_event(row, 10) is None
    assert repo.list() == []
    assert repo.cursor() == ("", "")


def test_disabling_cancels_unsubmitted_candidates_and_leaves_jobs_for_reconciliation(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    stamp = datetime.now(timezone.utc).isoformat()
    row = insert_event(database, event(identifier="pending-event", pts=20), stamp)
    candidate = repo.ingest_event(row, 10)
    repo.configure(enabled=False, threshold=40, experimental=True)
    assert repo.get(candidate)["state"] == "CANCELLED"
    assert repo.config()["enabled"] is False


def test_bad_or_non_score_visual_events_never_become_candidates(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    marker = event(identifier="marker-event", pts=10).model_copy(
        update={"type": "VISUAL_MARKER", "source": "vision.marker"}
    )
    row = insert_event(database, marker, datetime.now(timezone.utc).isoformat())
    assert repo.ingest_event(row, 10) is None
    assert repo.list() == []


def test_queue_full_backoff_is_persistent_and_bounded(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    stamp = datetime.now(timezone.utc).isoformat()
    row = insert_event(database, event(identifier="queue-event", pts=20), stamp)
    candidate_id = repo.ingest_event(row, 10)
    assert repo.evaluate(candidate_id, threshold=40, duration=30)["state"] == "PENDING_QUEUE"

    assert [item["candidate_id"] for item in repo.queueable()] == [candidate_id]
    assert repo.defer_candidate(candidate_id) == 1
    assert repo.queueable() == []
    assert repo.get(candidate_id)["retry_attempts"] == 1

    repo = AutomationRepository(database)
    assert repo.queueable() == []
    with sqlite3.connect(database) as db:
        db.execute(
            "UPDATE score_automation_candidates SET next_attempt_at=? WHERE candidate_id=?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), candidate_id),
        )
    assert [item["candidate_id"] for item in repo.queueable()] == [candidate_id]
    assert repo.defer_candidate(candidate_id) == 2
    assert repo.get(candidate_id)["retry_attempts"] == 2


def test_renderer_queue_backoff_avoids_hot_retry_loop(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    row = insert_event(
        database,
        event(identifier="render-queue-event", pts=20),
        datetime.now(timezone.utc).isoformat(),
    )
    candidate_id = repo.ingest_event(row, 10)
    repo.evaluate(candidate_id, threshold=40, duration=30)

    class CaptureStub:
        class Store:
            @staticmethod
            def config():
                return {"buffer_seconds": 60}

        store = Store()

    class LocalClipStub:
        calls = 0

        async def request_event(self, **_kwargs):
            self.calls += 1
            raise RenderError("queue_full")

    local = LocalClipStub()
    service = ScoreAutomationService(CaptureStub(), None, local, repo)
    asyncio.run(service._submit(repo.config()))
    asyncio.run(service._submit(repo.config()))

    candidate = repo.get(candidate_id)
    assert candidate["state"] == "PENDING_QUEUE"
    assert candidate["retry_attempts"] == 1
    assert local.calls == 1


def test_restart_reuses_pending_request_and_reconciles_existing_job(tmp_path):
    database = initialize_database(tmp_path)
    repo = AutomationRepository(database)
    repo.initialize()
    repo.begin_match()
    repo.configure(enabled=True, threshold=40, experimental=True)
    row = insert_event(
        database,
        event(identifier="restart-event", pts=20),
        datetime.now(timezone.utc).isoformat(),
    )
    candidate_id = repo.ingest_event(row, 10)
    repo.evaluate(candidate_id, threshold=40, duration=30)
    request_key = repo.get(candidate_id)["request_key"]

    class CaptureStub:
        class Store:
            @staticmethod
            def config():
                return {"buffer_seconds": 60}

        store = Store()

    class LocalClipStub:
        async def request_event(self, **kwargs):
            assert kwargs["request_key"] == request_key
            return {"id": "existing-render-job"}

        async def get(self, job_id):
            assert job_id == "existing-render-job"
            return {"id": job_id, "state": "READY"}

    service_after_restart = ScoreAutomationService(CaptureStub(), None, LocalClipStub(), repo)
    asyncio.run(service_after_restart._submit(repo.config()))
    assert repo.get(candidate_id)["job_id"] == "existing-render-job"
    assert repo.get(candidate_id)["state"] == "QUEUED"
    asyncio.run(service_after_restart._reconcile_jobs())
    assert repo.get(candidate_id)["state"] == "SUCCEEDED"


def test_low_threshold_requires_explicit_experimental_enable_but_can_be_disabled(tmp_path):
    repo = AutomationRepository(initialize_database(tmp_path))
    repo.initialize()
    service = ScoreAutomationService(None, None, None, repo)

    with pytest.raises(ValueError, match="experimental_threshold_requires_explicit_enable"):
        asyncio.run(service.configure(enabled=True, threshold=40, experimental=False))

    config = asyncio.run(service.configure(enabled=False, threshold=40, experimental=False))
    assert not config["enabled"]
    assert config["threshold"] == 40
