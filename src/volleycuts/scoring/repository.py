"""Bounded persistent state for opt-in score-driven local clips."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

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

    def configure(
        self,
        *,
        enabled: bool,
        threshold: int,
        experimental: bool,
        duration: float | None = None,
        clip_limit: int | None = None,
    ) -> dict:
        now = self._now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT enabled FROM score_automation_config WHERE id=1"
            ).fetchone()
            if not current:
                raise RuntimeError("automation_not_initialized")
            match = db.execute(
                "SELECT * FROM score_automation_matches WHERE state='OPEN'"
            ).fetchone()
            if enabled and not match:
                raise ValueError("match_required")
            if match and (
                (duration is not None and duration != match["duration"])
                or (clip_limit is not None and clip_limit != match["clip_limit"])
            ):
                raise ValueError("match_settings_locked")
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
            if duration is not None:
                after = min(5.0, duration / 6)
                db.execute(
                    "UPDATE score_automation_config SET duration=?,before_seconds=?,after_seconds=? WHERE id=1",
                    (duration, duration - after, after),
                )
            if clip_limit is not None:
                db.execute(
                    "UPDATE score_automation_config SET clip_limit=? WHERE id=1", (clip_limit,)
                )
            db.commit()
        return self.config()

    def begin_match(
        self,
        *,
        label: str = "",
        identifier: str | None = None,
        scope_kind: str = "MANUAL_MATCH",
        bot_run_id: str | None = None,
        clip_limit: int | None = None,
    ) -> dict:
        identifier = identifier or uuid4().hex
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT * FROM score_automation_matches WHERE id=?", (identifier,)
            ).fetchone()
            if previous:
                if (
                    scope_kind == "LIVE_WINDOW"
                    and previous["scope_kind"] == scope_kind
                    and previous["bot_run_id"] == bot_run_id
                ):
                    db.execute(
                        "UPDATE score_automation_matches SET state='OPEN',ended_at=NULL WHERE id=?",
                        (identifier,),
                    )
                    return dict(
                        db.execute(
                            "SELECT * FROM score_automation_matches WHERE id=?", (identifier,)
                        ).fetchone()
                    )
                return dict(previous)
            if db.execute("SELECT 1 FROM score_automation_matches WHERE state='OPEN'").fetchone():
                raise ValueError("match_already_open")
            config = db.execute("SELECT * FROM score_automation_config WHERE id=1").fetchone()
            number = db.execute("SELECT COUNT(*) FROM score_automation_matches").fetchone()[0] + 1
            db.execute(
                "INSERT INTO score_automation_matches(id,label,state,clip_limit,duration,started_at,scope_kind,bot_run_id) VALUES(?,?,'OPEN',?,?,?,?,?)",
                (
                    identifier,
                    label.strip() or f"Partida {number}",
                    clip_limit if clip_limit is not None else config["clip_limit"],
                    config["duration"],
                    self._now(),
                    scope_kind,
                    bot_run_id,
                ),
            )
            db.execute("UPDATE score_automation_config SET enabled=0 WHERE id=1")
        return self.match(identifier)

    def match(self, identifier: str | None = None) -> dict | None:
        with closing(self._connect()) as db:
            row = (
                db.execute(
                    "SELECT * FROM score_automation_matches WHERE id=?", (identifier,)
                ).fetchone()
                if identifier
                else db.execute(
                    "SELECT * FROM score_automation_matches WHERE state='OPEN'"
                ).fetchone()
            )
        return dict(row) if row else None

    def matches(self, limit: int = 50) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM score_automation_matches ORDER BY started_at DESC LIMIT ?",
                    (min(50, max(1, limit)),),
                )
            ]

    def end_match(self, identifier: str) -> dict:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM score_automation_matches WHERE id=?", (identifier,)
            ).fetchone()
            if not row:
                raise ValueError("match_not_found")
            if row["state"] == "OPEN":
                now = self._now()
                db.execute(
                    "UPDATE score_automation_matches SET state='CLOSED',ended_at=? WHERE id=?",
                    (now, identifier),
                )
                db.execute(
                    "UPDATE score_automation_config SET enabled=0,updated_at=? WHERE id=1", (now,)
                )
                db.execute(
                    "UPDATE score_automation_candidates SET state='CANCELLED',updated_at=? WHERE match_id=? AND state IN ('GROUPING','PENDING_QUEUE')",
                    (now, identifier),
                )
        return self.match(identifier)

    def pause_after_restart(self) -> None:
        # Keep match, quota and settings; only explicit user action resumes selection.
        with closing(self._connect()) as db, db:
            db.execute("UPDATE score_automation_config SET enabled=0 WHERE id=1")
            db.execute(
                "UPDATE score_automation_candidates SET state='CANCELLED',updated_at=? WHERE match_id IS NULL AND state IN ('GROUPING','PENDING_QUEUE')",
                (self._now(),),
            )

    def summary(self, match_id: str | None) -> dict:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT COUNT(*) AS candidates,
                COALESCE(SUM(state='SUCCEEDED'),0) AS generated,
                COALESCE(SUM(state='REJECTED'),0) AS rejected,
                COALESCE(SUM(state='FAILED'),0) AS errors,
                COALESCE(SUM(slot_reserved),0) AS reserved
                FROM score_automation_candidates WHERE match_id=?""",
                (match_id,),
            ).fetchone()
        return dict(row)

    def ranked_candidates(self, match_id: str, limit: int = 500) -> list[dict]:
        """Persistent ranking seam for a future end-of-match media selection policy."""
        with closing(self._connect()) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT candidate_id,score,event_pts,state,job_id FROM score_automation_candidates WHERE match_id=? AND score IS NOT NULL ORDER BY score DESC,event_pts,candidate_id LIMIT ?",
                    (match_id, min(500, max(1, limit))),
                )
            ]

    def claim_for_submission(self, candidate_id: str) -> bool:
        """Atomically reserve a match slot before invoking the idempotent renderer."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM score_automation_candidates WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
            match = db.execute(
                "SELECT * FROM score_automation_matches WHERE state='OPEN'"
            ).fetchone()
            enabled = db.execute(
                "SELECT enabled FROM score_automation_config WHERE id=1"
            ).fetchone()[0]
            if (
                not enabled
                or not row
                or not match
                or row["match_id"] != match["id"]
                or row["state"] not in {"PENDING_QUEUE", "SUBMITTING"}
            ):
                return False
            if row["slot_reserved"]:
                return True
            count = db.execute(
                "SELECT COUNT(*) FROM score_automation_candidates WHERE match_id=? AND slot_reserved=1",
                (match["id"],),
            ).fetchone()[0]
            error = "match_limit_reached" if count >= match["clip_limit"] else None
            if not error:
                duplicate = db.execute(
                    """SELECT 1 FROM score_automation_candidates
                    WHERE candidate_id<>? AND broadcaster_id=? AND stream_id=? AND epoch=? AND timeline_group=?
                    AND (slot_reserved=1 OR (match_id IS NULL AND state IN ('QUEUED','SUCCEEDED')))
                    AND event_pts-before_seconds < ? AND event_pts+after_seconds > ? LIMIT 1""",
                    (
                        candidate_id,
                        row["broadcaster_id"],
                        row["stream_id"],
                        row["epoch"],
                        row["timeline_group"],
                        row["event_pts"] + row["after_seconds"],
                        row["event_pts"] - row["before_seconds"],
                    ),
                ).fetchone()
                if duplicate:
                    error = "duplicate_window"
            if error:
                db.execute(
                    "UPDATE score_automation_candidates SET state='REJECTED',error_category=?,updated_at=? WHERE candidate_id=?",
                    (error, self._now(), candidate_id),
                )
                return False
            db.execute(
                "UPDATE score_automation_candidates SET state='SUBMITTING',slot_reserved=1,updated_at=? WHERE candidate_id=?",
                (self._now(), candidate_id),
            )
            return True

    def submitting(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM score_automation_candidates WHERE state='SUBMITTING'"
                )
            ]

    def recover_unsubmitted(self, candidate_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE score_automation_candidates SET slot_reserved=0,
                state=CASE WHEN match_id IN (SELECT id FROM score_automation_matches WHERE state='OPEN') THEN 'PENDING_QUEUE' ELSE 'CANCELLED' END
                WHERE candidate_id=? AND state='SUBMITTING'""",
                (candidate_id,),
            )

    def in_flight(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM score_automation_candidates WHERE state='QUEUED' AND job_id IS NOT NULL"
                )
            ]

    def clip_metadata(self, identifiers: list[str]) -> dict:
        if not identifiers:
            return {}
        placeholders = ",".join("?" for _ in identifiers)
        with closing(self._connect()) as db:
            return {
                row["job_id"]: dict(row)
                for row in db.execute(
                    f"""SELECT c.job_id,c.match_id,m.label AS match_label,c.score,c.classification,
                    c.confidence_json,c.reasons_json,c.assessment_version
                FROM score_automation_candidates c LEFT JOIN score_automation_matches m ON m.id=c.match_id
                WHERE c.job_id IN ({placeholders})""",
                    identifiers,
                )
            }

    def match_clip_ids(self, identifier: str) -> list[str]:
        with closing(self._connect()) as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT job_id FROM score_automation_candidates WHERE match_id=? AND job_id IS NOT NULL ORDER BY score DESC,created_at",
                    (identifier,),
                )
            ]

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
            config = db.execute("SELECT * FROM score_automation_config WHERE id=1").fetchone()
            if not config or not config["enabled"]:
                db.rollback()
                return None
            match = db.execute(
                "SELECT * FROM score_automation_matches WHERE state='OPEN'"
            ).fetchone()
            if not match:
                event = None
            elif (
                event is not None
                and match["scope_kind"] == "LIVE_WINDOW"
                and (
                    event.confidence < 0.7
                    or sorted(
                        b - a for a, b in zip(event.evidence["previous"], event.evidence["current"])
                    )
                    != [0, 1]
                )
            ):
                # Resets remain in vision history; they must not contaminate a
                # nearby observed activity candidate or manufacture another match.
                event = None
            elif event is not None:
                if match["stream_id"] is None:
                    db.execute(
                        "UPDATE score_automation_matches SET broadcaster_id=?,stream_id=? WHERE id=?",
                        (event.broadcaster_id, event.stream_id, match["id"]),
                    )
                elif (match["broadcaster_id"], match["stream_id"]) != (
                    event.broadcaster_id,
                    event.stream_id,
                ):
                    event = None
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
                        WHERE state='GROUPING' AND match_id=? AND broadcaster_id=? AND stream_id=? AND epoch=?
                        AND timeline_group=? AND first_pts<=? AND first_pts>=? AND last_pts<=?
                        ORDER BY last_pts DESC LIMIT 1""",
                        (
                            match["id"],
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
                            created_at,updated_at,match_id,before_seconds,after_seconds) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
                                match["id"],
                                match["duration"] - min(5.0, match["duration"] / 6),
                                min(5.0, match["duration"] / 6),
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
        score, reasons = candidate.score, candidate.reasons
        version, confidence = "ocr-reliability-legacy", None
        before = after = None
        with closing(self._connect()) as db:
            scope = db.execute(
                "SELECT m.scope_kind,m.duration FROM score_automation_candidates c JOIN score_automation_matches m ON m.id=c.match_id WHERE c.candidate_id=?",
                (candidate_id,),
            ).fetchone()
        if scope and scope["scope_kind"] == "LIVE_WINDOW":
            from volleycuts.scoring.highlights import assess, position, VERSION

            evaluated = [(assess(event), event) for event in events]
            best, selected_event = max(evaluated, key=lambda item: (item[0].score, -item[1].pts))
            score, reasons, confidence, version = best.score, best.reasons, best.confidence, VERSION
            if any(item[0].score == 0 for item in evaluated):
                score = 0
                reasons += ("Grupo contém mudança sem evidência confiável; não selecionado.",)
            activity_start = min(
                (
                    item[0].activity_start
                    for item in evaluated
                    if item[0].activity_start is not None
                ),
                default=None,
            )
            before, after, truncated = position(signals[-1].pts, activity_start, scope["duration"])
            if truncated:
                reasons += (
                    "Início da atividade excede a duração configurada; trecho inicial limitado.",
                )
        state = "PENDING_QUEUE" if score >= threshold else "REJECTED"
        error_category = None
        with closing(self._connect()) as db, db:
            if state == "PENDING_QUEUE":
                active = db.execute(
                    "SELECT COUNT(*) FROM score_automation_candidates WHERE state IN ('GROUPING','PENDING_QUEUE','SUBMITTING','QUEUED')"
                ).fetchone()[0]
                if active > 25:
                    state = "FAILED"
                    error_category = "queue_full"
            db.execute(
                """UPDATE score_automation_candidates SET score=?,classification=?,reasons_json=?,
                state=?,error_category=?,event_pts=?,updated_at=?,confidence_json=?,assessment_version=?,
                before_seconds=COALESCE(?,before_seconds),after_seconds=COALESCE(?,after_seconds)
                WHERE candidate_id=? AND state='GROUPING'""",
                (
                    score,
                    classification(score),
                    json.dumps(reasons),
                    state,
                    error_category,
                    signals[-1].pts,
                    self._now(),
                    json.dumps(confidence) if confidence else None,
                    version,
                    before,
                    after,
                    candidate_id,
                ),
            )
            # Keep automation metadata bounded; active candidates are never pruned.
            db.execute(
                """DELETE FROM score_automation_candidates WHERE candidate_id IN (
                SELECT candidate_id FROM score_automation_candidates
                WHERE match_id IS NULL AND state IN ('SUCCEEDED','FAILED','REJECTED','CANCELLED')
                ORDER BY updated_at DESC LIMIT -1 OFFSET 5000)"""
            )
        return self.get(candidate_id)

    def queueable(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM score_automation_candidates
                    WHERE state IN ('PENDING_QUEUE','SUBMITTING') AND (next_attempt_at IS NULL OR next_attempt_at<=?)
                    ORDER BY slot_reserved DESC,score DESC,created_at,candidate_id LIMIT 25""",
                    (self._now(),),
                )
            ]

    def defer_candidate(self, candidate_id: str, *, base_seconds: float = 1) -> int:
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT retry_attempts FROM score_automation_candidates WHERE candidate_id=? AND state IN ('PENDING_QUEUE','SUBMITTING')",
                (candidate_id,),
            ).fetchone()
            if row is None:
                return 0
            attempts = row[0] + 1
            delay = min(30, base_seconds * 2 ** min(attempts - 1, 5))
            next_attempt = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            db.execute(
                """UPDATE score_automation_candidates SET retry_attempts=?,next_attempt_at=?,updated_at=?,state='PENDING_QUEUE',slot_reserved=0
                WHERE candidate_id=? AND state IN ('PENDING_QUEUE','SUBMITTING')""",
                (attempts, next_attempt, self._now(), candidate_id),
            )
            return attempts

    def queued(self, candidate_id: str, job_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE score_automation_candidates SET state='QUEUED',job_id=?,updated_at=?
                WHERE candidate_id=? AND state IN ('PENDING_QUEUE','SUBMITTING')""",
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

    def fit_available_window(self, candidate_id: str, available_start: float) -> None:
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT * FROM score_automation_candidates WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
            if not row or row["slot_reserved"] or row["assessment_version"] != "highlights-1":
                return
            available_before = row["event_pts"] - available_start
            if 0 < available_before < row["before_seconds"]:
                after = row["after_seconds"] + row["before_seconds"] - available_before
                reasons = json.loads(row["reasons_json"]) + [
                    "Janela ajustada à mídia disponível no buffer; duração preservada."
                ]
                db.execute(
                    "UPDATE score_automation_candidates SET before_seconds=?,after_seconds=?,reasons_json=? WHERE candidate_id=? AND slot_reserved=0",
                    (available_before, after, json.dumps(reasons), candidate_id),
                )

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
                row["signal_confidence"] = json.loads(row.pop("confidence_json") or "null")
                row["events"] = [
                    json.loads(value[0])
                    for value in db.execute(
                        "SELECT event_json FROM score_automation_events WHERE candidate_id=? ORDER BY pts,event_id",
                        (row["candidate_id"],),
                    )
                ]
        return rows
