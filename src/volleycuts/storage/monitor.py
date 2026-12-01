"""SQLite repository for monitor configuration and observed stream sessions."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MonitorRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def config(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM monitor_config WHERE id=1").fetchone()
            return dict(row) if row else None

    def save_config(self, config: dict) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO monitor_config
                (id,broadcaster_id,login,display_name,profile_image_url,canonical_url,game_profile,auto_monitor)
                VALUES (1,:broadcaster_id,:login,:display_name,:profile_image_url,:canonical_url,:game_profile,:auto_monitor)
                ON CONFLICT(id) DO UPDATE SET broadcaster_id=excluded.broadcaster_id,login=excluded.login,
                display_name=excluded.display_name,profile_image_url=excluded.profile_image_url,
                canonical_url=excluded.canonical_url,game_profile=excluded.game_profile,auto_monitor=excluded.auto_monitor""",
                config,
            )

    def active(self, broadcaster_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM stream_sessions WHERE broadcaster_id=? AND confirmed_offline_at IS NULL ORDER BY id DESC LIMIT 1",
                (broadcaster_id,),
            ).fetchone()
            return dict(row) if row else None

    def by_stream(self, broadcaster_id: str, stream_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM stream_sessions WHERE broadcaster_id=? AND stream_id=?",
                (broadcaster_id, stream_id),
            ).fetchone()
            return dict(row) if row else None

    def observe(self, stream: dict) -> bool:
        with closing(self._connect()) as db, db:
            existing = db.execute(
                "SELECT id FROM stream_sessions WHERE stream_id=? AND broadcaster_id=?",
                (stream["id"], stream["user_id"]),
            ).fetchone()
            if existing:
                db.execute(
                    "UPDATE stream_sessions SET title=?,game_name=?,interruption_reason=NULL WHERE id=? AND confirmed_offline_at IS NULL",
                    (stream["title"], stream["game_name"], existing["id"]),
                )
                return False
            db.execute(
                """INSERT INTO stream_sessions (stream_id,broadcaster_id,title,game_name,twitch_started_at,monitored_at)
                          VALUES (?,?,?,?,?,?)""",
                (
                    stream["id"],
                    stream["user_id"],
                    stream["title"],
                    stream["game_name"],
                    stream["started_at"],
                    utc_now(),
                ),
            )
            return True

    def confirmed_offline(self, session_id: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE stream_sessions SET confirmed_offline_at=? WHERE id=? AND confirmed_offline_at IS NULL",
                (utc_now(), session_id),
            )

    def interrupt(self, broadcaster_id: str, reason: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE stream_sessions SET interruption_reason=? WHERE broadcaster_id=? AND confirmed_offline_at IS NULL",
                (reason, broadcaster_id),
            )

    def sessions(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute("SELECT * FROM stream_sessions ORDER BY id DESC LIMIT 100")
            ]
