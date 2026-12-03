"""Bounded persistent state for opt-in score-driven local clips."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from volleycuts.vision.models import VisualEvent


class AutomationRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def initialize(self) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO score_automation_config(id,updated_at) VALUES(1,?)",
                (self._now(),),
            )

    def config(self) -> dict:
        with closing(self._connect()) as db:
            row = dict(db.execute("SELECT * FROM score_automation_config WHERE id=1").fetchone())
        for key in ("enabled", "experimental"):
            row[key] = bool(row[key])
        return row

    def configure(self, *, enabled: bool, threshold: int, experimental: bool) -> dict:
        now = self._now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT enabled FROM score_automation_config WHERE id=1"
            ).fetchone()
            if not current:
                raise RuntimeError("automation_not_initialized")
            if enabled and not current[0]:
                latest = db.execute(
                    "SELECT created_at,id FROM vision_events ORDER BY created_at DESC,id DESC LIMIT 1"
                ).fetchone()
                cursor = tuple(latest) if latest else ("", "")
                db.execute(
                    "UPDATE score_automation_cursor SET created_at=?,event_id=? WHERE id=1",
                    cursor,
                )
            if not enabled:
                db.execute(
                    """UPDATE score_automation_candidates SET state='CANCELLED',updated_at=?
                    WHERE state IN ('GROUPING','PENDING_QUEUE')""",
                    (now,),
                )
            db.execute(
                """UPDATE score_automation_config SET enabled=?,threshold=?,experimental=?,updated_at=?
                WHERE id=1""",
                (int(enabled), threshold, int(experimental), now),
            )
            db.commit()
        return self.config()

    def cursor(self) -> tuple[str, str]:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT created_at,event_id FROM score_automation_cursor WHERE id=1"
            ).fetchone()
        return tuple(row)

    def events_after(self, cursor: tuple[str, str], limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id AS event_id,created_at,event_json FROM vision_events
                    WHERE (created_at>? OR (created_at=? AND id>?))
                    ORDER BY created_at,id LIMIT ?""",
                    (cursor[0], cursor[0], cursor[1], min(100, max(1, limit))),
                )
            ]

    def ingest_event(self, row: dict, group_window: float) -> str | None:
        now = self._now()
        try:
            event = VisualEvent.model_validate_json(row["event_json"])
            if event.type != "SCORE_CHANGED" or event.source != "vision.score":
                event = None
            else:
                from volleycuts.scoring.engine import ScoreSignal

                ScoreSignal.from_event(event)
        except Exception:
            event = None
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            config = db.execute("SELECT enabled FROM score_automation_config WHERE id=1").fetchone()
            if not config or not config[0]:
                db.rollback()
                return None
            candidate_id = None
            if event is not None:
                existing = db.execute(
                    "SELECT candidate_id FROM score_automation_events WHERE event_id=?",
                    (event.id,),
                ).fetchone()
                if existing:
                    candidate_id = existing[0]
                else:
                    candidate = db.execute(
                        """SELECT candidate_id,first_pts,last_pts FROM score_automation_candidates
                        WHERE state='GROUPING' AND broadcaster_id=? AND stream_id=? AND epoch=?
                        AND timeline_group=? AND first_pts<=? AND first_pts>=? AND last_pts<=?
                        ORDER BY last_pts DESC LIMIT 1""",
                        (
                            event.broadcaster_id,
                            event.stream_id,
                            event.epoch,
                            event.timeline_group,
                            event.pts,
                            event.pts - group_window,
                            event.pts,
                        ),
                    ).fetchone()
                    if candidate:
                        candidate_id = candidate["candidate_id"]
                        db.execute(
                            "UPDATE score_automation_candidates SET last_pts=?,event_pts=?,updated_at=? WHERE candidate_id=?",
                            (event.pts, event.pts, now, candidate_id),
                        )
                    else:
                        candidate_id = event.id
                        db.execute(
                            """INSERT INTO score_automation_candidates(candidate_id,broadcaster_id,
                            stream_id,epoch,timeline_group,first_pts,last_pts,event_pts,state,request_key,
                            created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                event.id,
                                event.broadcaster_id,
                                event.stream_id,
                                event.epoch,
                                event.timeline_group,
                                event.pts,
                                event.pts,
                                event.pts,
                                "GROUPING",
                                "score:" + event.id,
                                now,
                                now,
                            ),
                        )
                    db.execute(
                        "INSERT INTO score_automation_events VALUES(?,?,?,?)",
                        (event.id, candidate_id, row["event_json"], event.pts),
                    )
            previous_cursor = tuple(
                db.execute(
                    "SELECT created_at,event_id FROM score_automation_cursor WHERE id=1"
                ).fetchone()
            )
            next_cursor = (row["created_at"], row["event_id"])
            if next_cursor > previous_cursor:
                db.execute(
                    "UPDATE score_automation_cursor SET created_at=?,event_id=? WHERE id=1",
                    next_cursor,
                )
            db.commit()
        return candidate_id

    def grouping(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM score_automation_candidates WHERE state='GROUPING' ORDER BY created_at"
                )
            ]

    def candidate_events(self, candidate_id: str) -> list[str]:
        with closing(self._connect()) as db:
            return [
                row[0]
                for row in db.execute(
                    "SELECT event_json FROM score_automation_events WHERE candidate_id=? ORDER BY pts,event_id",
                    (candidate_id,),
                )
            ]

    def evaluate(self, candidate_id: str, *, threshold: int, duration: float) -> dict | None:
        from volleycuts.scoring.engine import (
            ScoreSignal,
            build_candidates,
            classification,
            clip_window,
        )

        events = [
            VisualEvent.model_validate_json(value) for value in self.candidate_events(candidate_id)
        ]
        signals = [ScoreSignal.from_event(event) for event in events]
        candidates, _ = build_candidates(
            signals, max(duration, max(s.pts for s in signals) + duration)
        )
        if len(candidates) != 1 or len(candidates[0].signals) != len(signals):
            self.finish(candidate_id, "FAILED", error="candidate_group_invalid")
            return None
        candidate = candidates[0]
        state = "PENDING_QUEUE" if candidate.score >= threshold else "REJECTED"
        error_category = None
        reasons = candidate.reasons
        with closing(self._connect()) as db, db:
            if state == "PENDING_QUEUE":
                existing = db.execute(
                    """SELECT candidate_id,event_pts FROM score_automation_candidates
                    WHERE candidate_id<>? AND broadcaster_id=? AND stream_id=? AND epoch=?
                    AND timeline_group=? AND state IN ('PENDING_QUEUE','QUEUED','SUCCEEDED')""",
                    (
                        candidate_id,
                        *signals[-1].context,
                    ),
                ).fetchall()
                duplicate = None
                for other in existing:
                    other_pts = other["event_pts"]
                    other_window = clip_window(
                        other_pts, other_pts, max(duration, other_pts + duration)
                    )
                    if max(candidate.start, other_window[0]) < min(candidate.end, other_window[1]):
                        duplicate = other["candidate_id"]
                        break
                if duplicate:
                    state = "REJECTED"
                    error_category = "duplicate_window"
                    reasons += ("janela_sobreposta:supressao_de_duplicata",)
                else:
                    active = db.execute(
                        """SELECT COUNT(*) FROM score_automation_candidates
                        WHERE state IN ('GROUPING','PENDING_QUEUE','QUEUED')"""
                    ).fetchone()[0]
                    if active >= 25:
                        state = "FAILED"
                        error_category = "queue_full"
            db.execute(
                """UPDATE score_automation_candidates SET score=?,classification=?,reasons_json=?,
                state=?,error_category=?,event_pts=?,updated_at=?
                WHERE candidate_id=? AND state='GROUPING'""",
                (
                    candidate.score,
                    classification(candidate.score),
                    json.dumps(reasons),
                    state,
                    error_category,
                    signals[-1].pts,
                    self._now(),
                    candidate_id,
                ),
            )
            # Keep automation metadata bounded; active candidates are never pruned.
            db.execute(
                """DELETE FROM score_automation_candidates WHERE candidate_id IN (
                SELECT candidate_id FROM score_automation_candidates
                WHERE state IN ('SUCCEEDED','FAILED','REJECTED','CANCELLED')
                ORDER BY updated_at DESC LIMIT -1 OFFSET 5000)"""
            )
        return self.get(candidate_id)

    def queueable(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM score_automation_candidates
                    WHERE state='PENDING_QUEUE' AND (next_attempt_at IS NULL OR next_attempt_at<=?)
                    ORDER BY created_at LIMIT 10""",
                    (self._now(),),
                )
            ]

    def defer_candidate(self, candidate_id: str, *, base_seconds: float = 1) -> int:
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT retry_attempts FROM score_automation_candidates WHERE candidate_id=? AND state='PENDING_QUEUE'",
                (candidate_id,),
            ).fetchone()
            if row is None:
                return 0
            attempts = row[0] + 1
            delay = min(30, base_seconds * 2 ** min(attempts - 1, 5))
            next_attempt = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            db.execute(
                """UPDATE score_automation_candidates SET retry_attempts=?,next_attempt_at=?,updated_at=?
                WHERE candidate_id=? AND state='PENDING_QUEUE'""",
                (attempts, next_attempt, self._now(), candidate_id),
            )
            return attempts

    def queued(self, candidate_id: str, job_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE score_automation_candidates SET state='QUEUED',job_id=?,updated_at=?
                WHERE candidate_id=? AND state='PENDING_QUEUE'""",
                (job_id, self._now(), candidate_id),
            )

    def finish(self, candidate_id: str, state: str, *, error: str | None = None) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE score_automation_candidates SET state=?,error_category=?,updated_at=?
                WHERE candidate_id=?""",
                (state, error, self._now(), candidate_id),
            )

    def get(self, candidate_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM score_automation_candidates WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
        return dict(row) if row else None

    def list(self, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            rows = [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM score_automation_candidates ORDER BY created_at DESC LIMIT ?",
                    (min(500, max(1, limit)),),
                )
            ]
            for row in rows:
                row["reasons"] = json.loads(row.pop("reasons_json"))
                row["events"] = [
                    json.loads(value[0])
                    for value in db.execute(
                        "SELECT event_json FROM score_automation_events WHERE candidate_id=? ORDER BY pts,event_id",
                        (row["candidate_id"],),
                    )
                ]
        return rows
