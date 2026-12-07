"""Learning memory: additive migration, reviews, readiness, training and VOD rerank."""

import asyncio
from dataclasses import replace
import json
import sqlite3
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from volleycuts.core.config import load_settings
from volleycuts.learning.features import FEATURE_NAMES, extract_features, snapshot
from volleycuts.learning.model import train_model
from volleycuts.learning.repository import LearningError, LearningRepository
from volleycuts.learning.service import LearningService
from volleycuts.storage.database import initialize_database
from volleycuts.web.app import create_app


def metadata(score, *, vod_id="vod-a", visual=None, job_id="job-a", profile_id="synthetic-scoreboard"):
    signals = {
        "visual": {
            "available": True,
            "duration_seconds": 10,
            "continuity": 0.9,
            "strength": 0.9,
            "scene_transition": False,
        },
        "audio": {"available": False},
        "score_context": {"tie": False, "lead_change": False, "streak": 1},
    }
    if visual is not None:
        signals["visual"].update(visual)
    return {
        "job_id": job_id,
        "vod_id": vod_id,
        "profile_id": profile_id,
        "profile": {"id": profile_id, "name": "Sintético", "calibration": "SYNTHETIC"},
        "score": score,
        "original_score": score,
        "signal_confidence": {"ocr": 0.95, "visual": 0.9, "audio": None},
        "reasons": ["Mudança de placar confirmada (+15)."],
        "signals": signals,
        "activity_start": 4.0,
        "activity_duration": 10.0,
        "activity_truncated": False,
        "assessment_version": "highlights-1",
        "feature_version": 2,
    }


def insert_clip(repo, clip_id, *, score=60, vod_id="vod-a", visual=None, origin="VOD_LOCAL", job_id="job-a"):
    data = metadata(score, vod_id=vod_id, visual=visual, job_id=job_id)
    with sqlite3.connect(repo.path) as db:
        db.execute(
            """INSERT INTO clips(id,request_key,broadcaster_id,title,requested_duration,
            origin,requested_at,state,storage_root,storage_limit,vod_metadata)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                clip_id,
                clip_id,
                "local-authorized",
                "Candidato sintético",
                30,
                origin,
                "2026-12-05T00:00:00+00:00",
                "READY",
                "/tmp",
                5368709120,
                json.dumps(data),
            ),
        )
    return data


def seeded(tmp_path):
    path = initialize_database(tmp_path / "data")
    return path, LearningRepository(path)


def add_review(repo, clip_id, decision, **options):
    insert_clip(
        repo,
        clip_id,
        score=options.pop("score", 60),
        vod_id=options.pop("vod_id", "vod-a"),
        visual=options.pop("visual", None),
        origin=options.pop("origin", "VOD_LOCAL"),
    )
    return repo.record_review(clip_id, decision, **options)


def test_schema_16_is_additive_and_keeps_legacy_reviews(tmp_path):
    path = initialize_database(tmp_path / "data")
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 16
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            "learning_examples",
            "learning_example_revisions",
            "learning_models",
            "learning_state",
            "rally_annotations",
            "highlight_reviews",
        } <= tables
        db.execute(
            """INSERT INTO highlight_reviews(
            clip_id,assessment_version,highlight_score,confidence_json,reasons_json,
            decision,reviewed_at) VALUES('legacy','highlights-1',77,'{}','[]','APPROVED','2026')"""
        )
        for table in (
            "learning_examples",
            "learning_example_revisions",
            "learning_models",
            "rally_annotations",
        ):
            db.execute(f"DROP TABLE {table}")
        db.execute("PRAGMA user_version=15")
    initialize_database(tmp_path / "data")
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 16
        assert db.execute("SELECT decision FROM highlight_reviews").fetchone()[0] == "APPROVED"
        assert db.execute("SELECT COUNT(*) FROM learning_state").fetchone()[0] == 1


def test_correction_updates_one_example_and_keeps_revision_history(tmp_path):
    _, repo = seeded(tmp_path)
    insert_clip(repo, "a" * 32, score=72)
    first = repo.record_review(
        "a" * 32,
        "APPROVED",
        rating=4,
        categories=["BOM_RALLY"],
        notes="Rally longo",
    )
    assert first["decision"] == "APPROVED" and first["rating"] == 4
    assert first["revision"] == 1 and first["feature_version"] == 2
    assert first["profile_id"] == "synthetic-scoreboard"
    assert first["original_score"] == 72 and first["signals"]["visual"]["available"] is True
    same = repo.record_review("a" * 32, "APPROVED")
    assert same["revision"] == 1
    corrected = repo.record_review("a" * 32, "REJECTED", rating=2, notes="Corte ruim")
    assert corrected["revision"] == 2 and corrected["decision"] == "REJECTED"
    with sqlite3.connect(repo.path) as db:
        assert db.execute("SELECT COUNT(*) FROM learning_examples").fetchone()[0] == 1
        revisions = db.execute(
            "SELECT revision,decision FROM learning_example_revisions"
        ).fetchall()
    assert revisions == [(1, "APPROVED")]
    with pytest.raises(LearningError, match="invalid_rating"):
        repo.record_review("a" * 32, "REJECTED", rating=9)
    with pytest.raises(LearningError, match="invalid_categories"):
        repo.record_review("a" * 32, "REJECTED", categories=["INVENTADA"])


def test_absence_of_review_is_not_a_rejection_and_ocr_is_not_sports_quality(tmp_path):
    _, repo = seeded(tmp_path)
    insert_clip(repo, "b" * 32, score=40)
    assert repo.stats()["total"] == 0
    value = snapshot(
        score=40,
        confidence={"ocr": 0.99, "visual": None, "audio": None},
        signals={"visual": {"available": False}, "audio": {"available": False}},
    )
    features = extract_features(value)
    assert features["ocr_confidence"] == pytest.approx(0.99)
    assert features["visual_available"] == 0 and features["audio_available"] == 0
    assert value["original_score"] == 40
    value = snapshot(
        score=40,
        confidence={"ocr": 0.99},
        signals={"visual": {"available": True, "continuity": 0.9, "strength": 0.9}},
    )
    assert extract_features(value)["visual_available"] == 1


def test_readiness_requires_8_8_3_and_ignores_live_or_legacy(tmp_path):
    _, repo = seeded(tmp_path)
    for index in range(7):
        add_review(repo, f"a{index:031d}", "APPROVED", vod_id=f"vod-{index % 3}")
    for index in range(8):
        add_review(repo, f"b{index:031d}", "REJECTED", vod_id=f"vod-{index % 3}")
    add_review(repo, "c" * 32, "APPROVED", origin="LOCAL_CAPTURE")
    assert repo.readiness()["ready"] is False
    add_review(repo, f"d{31:031d}", "APPROVED", vod_id="vod-2")
    readiness = repo.readiness()
    assert readiness["ready"] is True
    assert readiness["approved"] == 8 and readiness["rejected"] == 8
    assert readiness["vods"] >= 3


def example(index, decision, vod_id, score, visual):
    return {
        "clip_id": f"{index:032d}",
        "vod_id": vod_id,
        "decision": decision,
        "original_score": score,
        "confidence": {"ocr": 0.9, "visual": 0.9, "audio": None},
        "signals": {
            "visual": {
                "available": True,
                "duration_seconds": 10,
                "continuity": 0.95 if visual else 0.1,
                "strength": 0.95 if visual else 0.1,
            },
            "audio": {"available": False},
            "score_context": {},
        },
        "activity_duration": 10,
        "activity_truncated": False,
    }


def training_examples():
    values = []
    for index in range(8):
        values.append(example(index, "APPROVED", f"vod-{'abc'[index % 3]}", 50, True))
    for index in range(8):
        values.append(example(100 + index, "REJECTED", f"vod-{'abc'[index % 3]}", 70, False))
    return values


def test_train_compares_precision_and_blocks_inferior_activation(tmp_path):
    _, repo = seeded(tmp_path)
    service = LearningService(repo)
    assert all(row["vod_id"] for row in training_examples())
    model = train_model(training_examples(), created_at="2026-12-05T12:00:00+00:00")
    metrics = model["metrics"]
    assert metrics["split"] == "leave_one_vod_out"
    assert metrics["recommendation"] == "READY"
    assert metrics["adaptive"]["precision_at_10"] > metrics["baseline"]["precision_at_10"]
    assert metrics["adaptive"]["precision_at_20"] >= metrics["baseline"]["precision_at_20"]
    assert len(metrics["folds"]) == 3
    assert model["params"]["version"].startswith("adaptive-1-")
    assert model["params"]["weights"].__len__() == len(FEATURE_NAMES)

    repo.register_model(model)
    for index in range(8):
        add_review(
            repo,
            f"e{index:031d}",
            "APPROVED",
            vod_id=f"vod-{'abc'[index % 3]}",
            visual={"continuity": 0.95, "strength": 0.95},
        )
    for index in range(8):
        add_review(
            repo,
            f"f{index:031d}",
            "REJECTED",
            vod_id=f"vod-{'abc'[index % 3]}",
            visual={"continuity": 0.1, "strength": 0.1},
        )
    assert service.status()["readiness"]["ready"] is True
    assert service.status()["latest"]["model_id"] == model["model_id"]
    active = service.activate(model["model_id"])
    assert active["model_id"] == model["model_id"]
    assert service.snapshot_model()["params"]["version"] == model["version"]
    service.revert()
    assert service.snapshot_model() is None
    assert service.status()["models"]


def test_activation_requires_minimum_and_a_recommended_model(tmp_path):
    _, repo = seeded(tmp_path)
    service = LearningService(repo)
    with pytest.raises(LearningError, match="insufficient_examples"):
        service.train()
    model = train_model(training_examples(), created_at="2026-12-05T12:00:00+00:00")
    model["metrics"] = {**model["metrics"], "recommendation": "NOT_RECOMMENDED"}
    repo.register_model(model)
    with pytest.raises(LearningError):
        service.train()
    # A trained but inferior model can never be activated.
    with pytest.raises(LearningError, match="insufficient_examples"):
        service.activate(model["model_id"])


def test_adaptive_rank_records_original_adjustment_and_reasons(tmp_path):
    from tests.unit.test_vod_analysis import service_at

    path, _ = seeded(tmp_path)
    service = service_at(tmp_path)
    params = {
        "kind": "adaptive",
        "version": "adaptive-test",
        "feature_names": list(FEATURE_NAMES),
        "weights": [0.0] * len(FEATURE_NAMES),
        "bias": 10.0,
        "scale": 20.0,
    }
    job, _ = service.repo.enqueue_job(
        "fingerprint",
        {"limit": 10, "learning_model": {"version": "adaptive-test", "params": params}},
    )
    candidate = {
        "id": "candidate",
        "start": 0,
        "end": 30,
        "score": 50,
        "original_score": 50,
        "confidence": {"ocr": 0.9, "visual": 0.9, "audio": None},
        "reasons": ["base"],
        "signals": {"visual": {"available": True}, "audio": {}, "score_context": {}},
        "activity_start": 1,
        "activity_duration": 5,
        "activity_truncated": False,
        "feature_version": 2,
    }
    service.repo.add_candidate(job["id"], candidate)
    selected = service._rank(job)
    stored = service.repo.candidates(job["id"])[0]
    assert selected and selected[0]["id"] == "candidate"
    assert stored["original_score"] == 50 and stored["score"] == 70
    assert stored["adjustment"] == 20 and stored["model_version"] == "adaptive-test"
    assert stored["model_reasons"]


def test_vod_job_freezes_active_model_at_start(tmp_path, monkeypatch):
    from tests.unit.test_vod_analysis import FakeOCR, service_at

    path, repo = seeded(tmp_path)
    service = LearningService(repo)
    model = train_model(training_examples(), created_at="2026-12-05T12:00:00+00:00")
    repo.register_model(model)
    repo.activate_model(model["model_id"])
    vod = service_at(tmp_path, processor=FakeOCR, learning=service)
    source = tmp_path / "fixture.mp4"
    source.write_bytes(b"stub")
    import volleycuts.vod.service as module

    monkeypatch.setattr(
        module,
        "probe",
        AsyncMock(return_value={"duration": 2, "video": {"width": 4, "height": 4}}),
    )
    vod._frames = AsyncMock(return_value=bytes(4 * 4 * 3 * 6))

    async def exercise():
        await vod.start(
            source=str(source), profile_id="synthetic-scoreboard", consent=True
        )
        frozen = vod.current["learning_model"]
        service.revert()
        assert vod.current["learning_model"] is frozen
        assert frozen["model_id"] == model["model_id"]
        await vod.task

    asyncio.run(exercise())
    stored = vod.repo.latest()
    assert stored["learning_model"]["model_id"] == model["model_id"]
    assert stored["learning_model_version"] == model["version"]


def test_approve_and_review_endpoints_record_memory(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings)
    headers = {"Origin": "http://127.0.0.1:8000"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        repo = LearningRepository(app.state.learning.repo.path)
        insert_clip(repo, "a" * 32, score=68)
        approved = client.post(
            f"/api/v1/clips/{'a' * 32}/approve", json={}, headers=headers
        )
        assert approved.status_code == 200
        assert repo.by_clip("a" * 32)["decision"] == "APPROVED"
        reviewed = client.post(
            f"/api/v1/clips/{'a' * 32}/review",
            json={"decision": "REJECTED", "rating": 2, "categories": ["CORTE_RUIM"]},
            headers=headers,
        )
        assert reviewed.status_code == 200
        value = repo.by_clip("a" * 32)
        assert value["decision"] == "REJECTED" and value["rating"] == 2
        assert value["categories"] == ["CORTE_RUIM"]
        assert client.post("/api/v1/learning/train", json={}).status_code == 403
        blocked = client.post("/api/v1/learning/train", json={}, headers=headers)
        assert blocked.status_code == 409
        assert blocked.json()["detail"] == "insufficient_examples"
        status = client.get("/api/v1/learning/status").json()
        assert status["readiness"]["ready"] is False
        assert status["stats"]["total"] == 1
