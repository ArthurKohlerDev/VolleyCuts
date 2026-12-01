"""Versioned capture settings and observed segment metadata."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class CaptureStore:
    def __init__(self, database: Path):
        self.database = database

    def _connect(self):
        connection = sqlite3.connect(self.database, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def config(self) -> dict:
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT * FROM capture_config WHERE id=1").fetchone())

    def update(
        self,
        *,
        enabled: bool,
        consent: bool,
        auto_start: bool,
        quality: str,
        buffer_seconds: int,
        max_bytes: int,
        min_free_bytes: int,
        directory: str,
    ):
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE capture_config SET enabled=?,consent=?,auto_start=?,quality=?,
                buffer_seconds=?,max_bytes=?,min_free_bytes=?,directory=? WHERE id=1""",
                (
                    int(enabled),
                    int(consent),
                    int(auto_start),
                    quality,
                    buffer_seconds,
                    max_bytes,
                    min_free_bytes,
                    directory,
                ),
            )

    def record(
        self,
        *,
        stream_id: str,
        broadcaster_id: str,
        epoch: str,
        sequence: int,
        relative_path: str,
        size: int,
        video_codec: str,
        audio_codec: str,
        video_start: float,
        video_end: float,
        audio_start: float,
        audio_end: float,
        duration: float,
        integrity: str,
        utc_start: str | None,
        monotonic_start: float | None,
    ):
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT OR IGNORE INTO capture_segments(stream_id,broadcaster_id,epoch,
                sequence,relative_path,size,video_codec,audio_codec,video_start,video_end,audio_start,
                audio_end,duration,integrity,observed_at,utc_start,monotonic_start)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    stream_id,
                    broadcaster_id,
                    epoch,
                    sequence,
                    relative_path,
                    size,
                    video_codec,
                    audio_codec,
                    video_start,
                    video_end,
                    audio_start,
                    audio_end,
                    duration,
                    integrity,
                    datetime.now(timezone.utc).isoformat(),
                    utc_start,
                    monotonic_start,
                ),
            )

    def segments(self, *, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM capture_segments ORDER BY id DESC LIMIT ?", (limit,)
                )
            ]

    def segment_paths(self) -> set[str]:
        with closing(self._connect()) as db:
            return {row[0] for row in db.execute("SELECT relative_path FROM capture_segments")}

    def summary(self) -> dict:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(size),0),COALESCE(SUM(duration),0) "
                "FROM capture_segments"
            ).fetchone()
            return {"segments": row[0], "bytes": row[1], "seconds": max(0.0, row[2])}
