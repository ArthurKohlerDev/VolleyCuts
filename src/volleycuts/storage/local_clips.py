"""Independent destination preference for local renders, never official Twitch clips."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from volleycuts.storage.render_jobs import ACTIVE_STATES


class LocalStorageError(Exception):
    def __init__(
        self, category: str, *, free_bytes: int | None = None, used_bytes: int | None = None
    ):
        self.free_bytes, self.used_bytes = free_bytes, used_bytes
        super().__init__(category)


class LocalStorageRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def config(self) -> dict:
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT * FROM local_clip_storage_config WHERE id=1").fetchone())

    def save(
        self, directory: str, storage_limit: int, min_free_bytes: int, volume_serial: str
    ) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            marks = ",".join("?" for _ in ACTIVE_STATES)
            if db.execute(
                f"SELECT 1 FROM local_render_jobs WHERE state IN ({marks}) LIMIT 1", ACTIVE_STATES
            ).fetchone():
                raise LocalStorageError("local_storage_busy")
            if db.execute(
                "SELECT 1 FROM vod_jobs WHERE state IN ('ANALYZING','RANKING','RENDERING') LIMIT 1"
            ).fetchone():
                raise LocalStorageError("local_storage_busy")
            db.execute(
                "UPDATE local_clip_storage_config SET directory=?,storage_limit=?,min_free_bytes=?,volume_serial=?,verified_at=? WHERE id=1",
                (
                    directory,
                    storage_limit,
                    min_free_bytes,
                    volume_serial,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
