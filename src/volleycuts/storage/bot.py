"""Bot intent, stream identity and provisional volume windows; never credentials."""

from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
from pathlib import Path
from uuid import uuid4


class BotRepository:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def config(self) -> dict:
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT * FROM bot_config WHERE id=1").fetchone())

    def set_flags(self, **flags: bool) -> None:
        if not flags or set(flags) - {
            "requested",
            "owned_capture",
            "owned_vision",
            "owned_monitor",
        }:
            raise ValueError("invalid_bot_flags")
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE bot_config SET " + ",".join(f"{key}=?" for key in flags) + " WHERE id=1",
                tuple(int(v) for v in flags.values()),
            )

    def recover_startup(self) -> None:
        # Before starting module workers, clear only the lifecycle flags owned by the bot.
        with closing(self._connect()) as db, db:
            cfg = db.execute("SELECT * FROM bot_config WHERE id=1").fetchone()
            if cfg["owned_vision"]:
                row = db.execute("SELECT config_json FROM vision_config WHERE id=1").fetchone()
                value = json.loads(row[0])
                value["enabled"] = False
                db.execute(
                    "UPDATE vision_config SET config_json=? WHERE id=1", (json.dumps(value),)
                )
            if cfg["owned_capture"]:
                db.execute("UPDATE capture_config SET enabled=0,auto_start=0 WHERE id=1")
            db.execute(
                "UPDATE bot_config SET requested=0,owned_capture=0,owned_vision=0,owned_monitor=0 WHERE id=1"
            )

    def preferences(self, window_seconds: int, window_limit: int) -> dict:
        if not 300 <= window_seconds <= 7200 or not 1 <= window_limit <= 10:
            raise ValueError("invalid_volume_policy")
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE bot_config SET window_seconds=?,window_limit=? WHERE id=1",
                (window_seconds, window_limit),
            )
        return self.config()

    def run(self, broadcaster_id: str, stream_id: str, now: float) -> dict:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cfg = db.execute("SELECT * FROM bot_config WHERE id=1").fetchone()
            db.execute(
                "INSERT OR IGNORE INTO bot_runs(id,broadcaster_id,stream_id,started_at,window_seconds,window_limit) VALUES(?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    broadcaster_id,
                    stream_id,
                    now,
                    cfg["window_seconds"],
                    cfg["window_limit"],
                ),
            )
            db.execute(
                "UPDATE bot_runs SET state='ACTIVE' WHERE broadcaster_id=? AND stream_id=?",
                (broadcaster_id, stream_id),
            )
            return dict(
                db.execute(
                    "SELECT * FROM bot_runs WHERE broadcaster_id=? AND stream_id=?",
                    (broadcaster_id, stream_id),
                ).fetchone()
            )

    def latest_run(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM bot_runs ORDER BY started_at DESC LIMIT 1").fetchone()
            return dict(row) if row else None

    def window(self, run: dict, now: float) -> int:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT last_window FROM bot_runs WHERE id=?", (run["id"],)
            ).fetchone()[0]
            index = max(previous, int(max(0, now - run["started_at"]) // run["window_seconds"]))
            db.execute("UPDATE bot_runs SET last_window=? WHERE id=?", (index, run["id"]))
        return index

    def mark_run(self, identifier: str, state: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("UPDATE bot_runs SET state=? WHERE id=?", (state, identifier))

    def failure(self, category: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE bot_config SET last_failure=?,failure_at=? WHERE id=1",
                (category, datetime.now(timezone.utc).isoformat()),
            )

    def totals(self, identifier: str | None) -> dict:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT COUNT(*) AS candidates,
                COALESCE(SUM(c.state='SUCCEEDED'),0) AS generated,
                COALESCE(SUM(c.state IN ('GROUPING','PENDING_QUEUE','SUBMITTING','QUEUED')),0) AS pending,
                COALESCE(SUM(c.state='FAILED'),0) AS errors
                FROM score_automation_candidates c JOIN score_automation_matches m ON m.id=c.match_id
                WHERE m.bot_run_id=?""",
                (identifier,),
            ).fetchone()
        return dict(row)

    def latest_clip_error(self, identifier: str | None) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT c.candidate_id,c.updated_at FROM score_automation_candidates c JOIN score_automation_matches m ON m.id=c.match_id WHERE m.bot_run_id=? AND c.state='FAILED' ORDER BY c.updated_at DESC LIMIT 1",
                (identifier,),
            ).fetchone()
        return dict(row) if row else None
