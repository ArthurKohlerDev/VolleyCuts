import asyncio
from dataclasses import replace
import json
import time

import numpy as np
import pytest

from tests.unit.test_score_automation_repository import event as base_event, insert_event
from volleycuts.scoring.engine import ScoreSignal, score_signal
from volleycuts.scoring.highlights import assess, position
from volleycuts.vision.activity import ActivityAnalyzer, pcm_energy
from volleycuts.vision.models import Frame, HighlightConfig, ActivityRegion, initial_profiles


def event(identifier="fixture", pts=10, **kwargs):
    return base_event(identifier=identifier, pts=pts, **kwargs)


def frame(index, *, active=False, menu=False, context="group"):
    image = np.zeros((360, 640, 3), dtype=np.uint8)
    if active:
        x = 80 + (index * 170) % 400
        image[160:280, x : x + 100] = 255
    if menu:
        image[:] = 255 if index % 2 else 0
    return Frame(
        "b",
        "s",
        "e",
        context,
        index // 6 + 1,
        index // 6,
        index,
        index / 3,
        640,
        360,
        image.tobytes(),
    )


def measured(*, active=False, menu=False):
    analyzer = ActivityAnalyzer(HighlightConfig(), initial_profiles()[1])
    for i in range(50):
        analyzer.observe(frame(i, active=active, menu=menu))
    value = event(identifier="fixture", pts=16, confidence=1)
    return analyzer, value.model_copy(
        update={"evidence": {**value.evidence, "highlights": analyzer.evidence(value)}}
    )


def test_common_point_prolonged_motion_menu_and_legacy_comparison():
    results = {}
    for name, options in (
        ("common", {}),
        ("prolonged", {"active": True}),
        ("menu", {"menu": True}),
    ):
        analyzer, value = measured(**options)
        results[name] = {
            "old": score_signal(ScoreSignal.from_event(value))[0],
            "new": assess(value).score,
        }
        assert analyzer.status()["history_samples"] <= 512
    assert results["common"]["new"] < 40
    assert results["prolonged"]["new"] >= 60
    assert results["menu"]["new"] < 40
    assert all(v["old"] == 60 for v in results.values())
    print("same_synthetic_events_comparison=" + json.dumps(results))


def test_unreliable_change_and_audio_alone_never_gain_highlight_priority():
    _, value = measured(active=True)
    assert assess(value.model_copy(update={"confidence": 0.3})).score == 0
    assert (
        assess(
            value.model_copy(update={"evidence": {"previous": [10, 8], "current": [0, 0]}})
        ).score
        == 0
    )
    _, quiet = measured()
    signals = quiet.evidence["highlights"]
    signals["audio"] = {"available": True, "relative_peak": 10, "peak_seconds": 0.5}
    assert assess(quiet).score < 40
    assert assess(value).confidence["audio"] is None


def test_hud_exclusion_camera_cuts_gaps_duplicates_and_bounded_history():
    analyzer = ActivityAnalyzer(HighlightConfig(), initial_profiles()[1])
    for i in range(1500):
        value = frame(i)
        image = np.frombuffer(value.rgb, np.uint8).copy().reshape(360, 640, 3)
        image[:85] = 255 if i % 2 else 0
        analyzer.observe(replace(value, rgb=image.tobytes()))
    assert max(r[1] for r in analyzer.samples) == 0
    assert len(analyzer.samples) == 512
    analyzer.observe(frame(1499, active=True))
    assert len(analyzer.samples) == 512
    analyzer.observe(frame(1600, active=True))
    assert not analyzer.samples
    analyzer.observe(frame(1601, active=True, context="new"))
    assert not analyzer.samples


def test_relative_audio_requires_baseline_and_suppresses_stationary_loud_sound():
    analyzer = ActivityAnalyzer(HighlightConfig(audio_enabled=True), initial_profiles()[1])
    samples = tuple((i / 10, 0.02 if i < 95 else 0.2) for i in range(101))
    analyzer.observe(replace(frame(30), audio=samples))
    value = event(pts=10)
    evidence = analyzer.evidence(value)["audio"]
    assert evidence["available"] and evidence["relative_peak"] == pytest.approx(10)
    assert evidence["peak_seconds"] == pytest.approx(0.6)
    other = ActivityAnalyzer(HighlightConfig(audio_enabled=True), initial_profiles()[1])
    other.observe(replace(frame(30), audio=tuple((i / 10, 0.2) for i in range(101))))
    assert other.evidence(value)["audio"]["relative_peak"] == pytest.approx(1)
    raw = np.full(8000, 0.1, dtype="<f4").tobytes()
    assert len(pcm_energy(raw, 4)) == 10
    with pytest.raises(ValueError):
        pcm_energy(b"bad", 0)


def test_tie_lead_change_streak_and_reset_do_not_infer_match_rules():
    analyzer = ActivityAnalyzer(HighlightConfig(), initial_profiles()[1])

    def observe(identifier, previous, current, confidence=1.0):
        value = event(identifier=identifier, confidence=confidence).model_copy(
            update={"evidence": {"previous": previous, "current": current}}
        )
        return analyzer.evidence(value)["score_context"]

    assert observe("a", [9, 10], [10, 10])["tie"]
    assert observe("b", [10, 10], [11, 10])["lead_change"]
    assert observe("c", [11, 10], [12, 10])["streak"] == 3
    assert observe("c", [11, 10], [12, 10])["streak"] == 0
    assert observe("d", [12, 10], [0, 0])["streak"] == 0
    assert observe("low", [0, 0], [1, 0], confidence=0.6)["streak"] == 0
    assert observe("recovered", [1, 0], [2, 0])["streak"] == 1


def test_activity_errors_and_overspecified_regions_are_isolated():
    analyzer = ActivityAnalyzer(
        HighlightConfig(exclude=[ActivityRegion(x=0, y=0, width=1, height=1)]),
        initial_profiles()[1],
    )
    for i in range(3):
        analyzer.observe(frame(i, active=True))
    assert analyzer.disabled and analyzer.status()["error"]
    assert not analyzer.evidence(event())["visual"]["available"]
    with pytest.raises(ValueError):
        HighlightConfig(playfield={"x": 0.9, "width": 0.5})


def test_window_preserves_configured_length_and_activity_start_when_it_fits():
    before, after, truncated = position(100, 73, 30)
    assert before + after == 30 and 100 - before <= 73 and not truncated
    assert position(100, 60, 30)[2]
    for length in (5, 30, 60):
        a, b, _ = position(100, 99, length)
        assert a > 0 and b > 0 and a + b == length


def test_new_bot_assessment_persists_and_does_not_spend_quota_on_common_events(tmp_path):
    from tests.unit.test_bot import Harness

    async def exercise():
        h = Harness(tmp_path)
        h.repo.preferences(300, 1)
        await h.running()
        _, quiet = measured()
        row = insert_event(h.database, quiet, "2026-12-03T00:00:00+00:00")
        key = h.auto_repo.ingest_event(row, 0)
        first = h.auto_repo.evaluate(key, threshold=60, duration=30)
        assert first["state"] == "REJECTED" and first["assessment_version"] == "highlights-1"
        assert h.auto_repo.summary(h.auto_repo.match()["id"])["reserved"] == 0
        # Real activity measurements on synthetic pixels are persisted with the event.
        _, intense = measured(active=True)
        intense = intense.model_copy(update={"id": "intense", "pts": 100})
        row = insert_event(h.database, intense, "2026-12-03T00:00:01+00:00")
        key = h.auto_repo.ingest_event(row, 0)
        chosen = h.auto_repo.evaluate(key, threshold=60, duration=30)
        assert (
            chosen["state"] == "PENDING_QUEUE" and json.loads(chosen["confidence_json"])["ocr"] == 1
        )
        assert h.auto_repo.ingest_event(row, 0) == key
        assert len(h.auto_repo.list()) == 2
        h.clock.advance(301)
        h.vision.frames += 1
        await h.bot.tick()
        assert h.bot.state == "RUNNING"

    asyncio.run(exercise())


def test_fixed_memory_and_measured_activity_cost(capsys):
    import tracemalloc

    frames = [frame(i, active=True) for i in range(12)]
    analyzer = ActivityAnalyzer(HighlightConfig(), initial_profiles()[1])
    analyzer.observe(frames[0])  # lazy import warmup excluded
    tracemalloc.start()
    began, cpu = time.perf_counter(), time.process_time()
    for i in range(1000):
        analyzer.observe(replace(frames[i % 12], index=i, pts=i / 3))
    wall, cpu = time.perf_counter() - began, time.process_time() - cpu
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(analyzer.samples) <= 512 and analyzer.previous.size <= 96 * 54
    assert not analyzer.disabled and wall < 20 and peak < 16 * 1024**2
    print(
        json.dumps(
            {
                "activity_frames": 1000,
                "wall_seconds": wall,
                "process_cpu_seconds": cpu,
                "python_peak_bytes": peak,
                "maximum_call_seconds": analyzer.maximum_seconds,
            }
        )
    )


def test_annotation_evaluation_counts_misses_duplicates_latency_and_reviews():
    from volleycuts.scoring.evaluation import evaluate

    annotations = [
        {"session": "a", "start": 0, "end": 30},
        {"session": "a", "start": 60, "end": 90},
    ]
    predictions = [
        {
            "session": "a",
            "start": 0,
            "end": 30,
            "score": 80,
            "review": "APPROVED",
            "latency_seconds": 8,
        },
        {"session": "a", "start": 0, "end": 30, "score": 60, "review": "REJECTED"},
        {"session": "b", "start": 60, "end": 90, "score": 60},
    ]
    metrics = evaluate(annotations, predictions)
    assert (
        metrics["matched"],
        metrics["missed"],
        metrics["duplicates"],
        metrics["false_positives"],
    ) == (1, 1, 1, 2)
    assert metrics["approval"] == 0.5 and metrics["mean_latency_seconds"] == 8
    assert evaluate([], [])["approval"] is None


def test_optional_signal_configuration_is_live_safe_and_persistent(tmp_path):
    from fastapi.testclient import TestClient
    from volleycuts.web.app import create_app
    from volleycuts.core.config import load_settings

    app = create_app(
        replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        config = client.get("/api/v1/bot/analysis").json()["config"]
        assert config["audio_enabled"] is False
        assert client.put("/api/v1/bot/analysis", json=config).status_code == 403
        app.state.bot.requested = True
        config["audio_enabled"] = True
        result = client.put(
            "/api/v1/bot/analysis", json=config, headers={"Origin": "http://127.0.0.1:8000"}
        )
        assert result.status_code == 200
        assert app.state.vision.extractor.audio_enabled
        assert app.state.capture.state == "DISABLED" and not app.state.vision.tasks
        config["audio_enabled"] = False
        assert (
            client.put(
                "/api/v1/bot/analysis", json=config, headers={"Origin": "http://127.0.0.1:8000"}
            ).status_code
            == 200
        )
        assert app.state.vision.repo.config().highlights.audio_enabled is False
        assert (
            client.put(
                "/api/v1/bot/analysis",
                json={**config, "playfield": {"x": 0.9, "width": 0.9}},
                headers={"Origin": "http://127.0.0.1:8000"},
            ).status_code
            == 422
        )


def test_review_records_assessment_and_retains_clip_without_training(tmp_path):
    from tests.unit.test_automation_matches import repository, candidate
    from volleycuts.storage.clips import ClipRepository
    import sqlite3

    repo, match = repository(tmp_path)
    key = candidate(repo, 100)
    assert repo.claim_for_submission(key)
    clip_id = "a" * 32
    repo.queued(key, clip_id)
    with sqlite3.connect(repo.path) as db:
        db.execute(
            "UPDATE score_automation_candidates SET assessment_version='highlights-1',confidence_json=? WHERE candidate_id=?",
            (json.dumps({"ocr": 0.9}), key),
        )
        db.execute(
            "INSERT INTO clips(id,request_key,broadcaster_id,requested_duration,origin,requested_at,state,storage_root,storage_limit) VALUES(?,?,?,30,'LOCAL_CAPTURE',?,'READY','',5368709120)",
            (clip_id, clip_id, "source", "2026-12-03"),
        )
    clips = ClipRepository(repo.path)
    assert clips.approval(clip_id, "APPROVED") and clips.approval(clip_id, "APPROVED")
    assert clips.approval(clip_id, "REJECTED")
    with sqlite3.connect(repo.path) as db:
        rows = db.execute(
            "SELECT decision,highlight_score,confidence_json FROM highlight_reviews ORDER BY id"
        ).fetchall()
    assert [r[0] for r in rows] == ["APPROVED", "REJECTED"]
    assert clips.get(clip_id)["state"] == "READY" and repo.get(key)["score"] == rows[0][1]
