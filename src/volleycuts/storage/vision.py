"""Bounded visual metadata and frame watermark; no images are persisted."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from volleycuts.vision.models import Profile, VisionConfig, initial_profiles


class VisionRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def initialize(self):
        with closing(self._connect()) as db, db:
            for profile in initial_profiles():
                db.execute(
                    "INSERT OR IGNORE INTO vision_profiles VALUES(?,?,?)",
                    (profile.id, profile.model_dump_json(), datetime.now(timezone.utc).isoformat()),
                )

    def config(self) -> VisionConfig:
        with closing(self._connect()) as db:
            row = db.execute("SELECT config_json FROM vision_config WHERE id=1").fetchone()
            return VisionConfig.model_validate_json(row[0])

    def save_config(self, config: VisionConfig):
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE vision_config SET config_json=? WHERE id=1", (config.model_dump_json(),)
            )

    def profile(self, identifier: str) -> Profile | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT profile_json FROM vision_profiles WHERE id=?", (identifier,)
            ).fetchone()
            return Profile.model_validate_json(row[0]) if row else None

    def profiles(self) -> list[Profile]:
        with closing(self._connect()) as db:
            return [
                Profile.model_validate_json(r[0])
                for r in db.execute("SELECT profile_json FROM vision_profiles ORDER BY id")
            ]

    def save_profile(self, profile: Profile):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT COUNT(*) FROM vision_profiles").fetchone()[0]
            if (
                count >= 16
                and not db.execute(
                    "SELECT 1 FROM vision_profiles WHERE id=?", (profile.id,)
                ).fetchone()
            ):
                raise ValueError("profile_limit")
            db.execute(
                """INSERT INTO vision_profiles VALUES(?,?,?) ON CONFLICT(id) DO UPDATE
                SET profile_json=excluded.profile_json,updated_at=excluded.updated_at""",
                (profile.id, profile.model_dump_json(), datetime.now(timezone.utc).isoformat()),
            )

    def watermark(self, profile_id: str) -> tuple[int, int]:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT segment_id,frame_index FROM vision_progress WHERE profile_id=?",
                (profile_id,),
            ).fetchone()
            return tuple(row) if row else (0, -1)

    def record_frame(self, profile_id, frame, events) -> int:
        now = datetime.now(timezone.utc)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT segment_id,frame_index FROM vision_progress WHERE profile_id=?",
                (profile_id,),
            ).fetchone()
            if previous and tuple(previous) >= frame.key:
                return 0
            inserted = 0
            for event in events:
                inserted += db.execute(
                    "INSERT OR IGNORE INTO vision_events VALUES(?,?,?,?,?,?)",
                    (
                        event.id,
                        event.model_dump_json(),
                        now.isoformat(),
                        event.pts,
                        event.stream_id,
                        event.epoch,
                    ),
                ).rowcount
            db.execute(
                """INSERT INTO vision_progress VALUES(?,?,?) ON CONFLICT(profile_id)
                DO UPDATE SET segment_id=excluded.segment_id,frame_index=excluded.frame_index""",
                (profile_id, *frame.key),
            )
            db.execute(
                "DELETE FROM vision_events WHERE created_at<?",
                ((now - timedelta(days=7)).isoformat(),),
            )
            db.execute("""DELETE FROM vision_events WHERE id NOT IN (
                SELECT id FROM vision_events ORDER BY created_at DESC,id DESC LIMIT 5000)""")
            return inserted

    def events(self, limit=100):
        with closing(self._connect()) as db:
            return [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT event_json FROM vision_events ORDER BY created_at DESC,id DESC LIMIT ?",
                    (min(500, max(1, limit)),),
                )
            ]
