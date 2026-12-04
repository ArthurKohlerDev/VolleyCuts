import sqlite3

import pytest

from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import Frame, Profile, VisionConfig, VisualEvent


def test_profiles_watermark_and_events_are_persistent_and_idempotent(tmp_path):
    path = initialize_database(tmp_path)
    repo = VisionRepository(path)
    repo.initialize()
    configured = Profile(id="my-profile", name="User fixture", calibration="USER_CONFIGURED")
    repo.save_profile(configured)
    repo.initialize()
    assert repo.profile("my-profile") == configured
    config = VisionConfig(profile_id="my-profile", fps=2)
    repo.save_config(config)
    assert repo.config() == config
    frame = Frame("b", "s", "a" * 32, "g", 1, 0, 3, 1.4, 4, 4, b"not-persisted")
    event = VisualEvent(
        id="event-1",
        type="SCORE_CHANGED",
        broadcaster_id="b",
        stream_id="s",
        epoch="a" * 32,
        timeline_group="g",
        pts=1.4,
        confidence=0.9,
        source="vision.score",
        detector_version="vision-1.0",
        evidence={"current": [1, 0]},
    )
    assert repo.record_frame("my-profile", frame, [event]) == 1
    assert repo.record_frame("my-profile", frame, [event]) == 0
    restarted = VisionRepository(path)
    assert restarted.watermark("my-profile") == frame.key
    assert restarted.events() == [event.model_dump()]
    with sqlite3.connect(path) as db:
        assert "not-persisted" not in str(db.execute("SELECT * FROM vision_events").fetchall())


def test_event_retention_and_profile_capacity_are_bounded(tmp_path):
    path = initialize_database(tmp_path)
    repo = VisionRepository(path)
    repo.initialize()
    for i in range(14):
        repo.save_profile(Profile(id=f"test-{i}", name="Test"))
    with pytest.raises(ValueError, match="profile_limit"):
        repo.save_profile(Profile(id="excess", name="Test"))
    repo.save_profile(Profile(id="test-0", name="Updated"))
    with sqlite3.connect(path) as db:
        db.executemany(
            "INSERT INTO vision_events VALUES(?,?,?,?,?,?)",
            [(str(i), "{}", "2099-01-01T00:00:00+00:00", float(i), "s", "e") for i in range(5003)],
        )
        db.execute("INSERT INTO vision_events VALUES('old','{}','2000-01-01',0,'s','e')")
    frame = Frame("b", "s", "e", "g", 1, 0, 0, 1.0, 4, 4, b"")
    repo.record_frame("test-0", frame, [])
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM vision_events").fetchone()[0] == 5000
        assert db.execute("SELECT 1 FROM vision_events WHERE id='old'").fetchone() is None


def test_migration_eight_preserves_previous_tables_and_values(tmp_path):
    path = initialize_database(tmp_path)
    with sqlite3.connect(path) as db:
        for table in ("vision_config", "vision_profiles", "vision_events", "vision_progress"):
            db.execute(f"DROP TABLE {table}")
        db.execute("PRAGMA user_version=7")
        db.execute("UPDATE capture_config SET buffer_seconds=240 WHERE id=1")
        db.execute("UPDATE clip_config SET duration=45 WHERE id=1")
    initialize_database(tmp_path)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 14
        assert db.execute("SELECT buffer_seconds FROM capture_config").fetchone()[0] == 240
        assert db.execute("SELECT duration FROM clip_config").fetchone()[0] == 45
