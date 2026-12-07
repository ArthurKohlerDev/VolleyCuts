"""Transactional clip configuration and persistent work records."""

from __future__ import annotations

import sqlite3
import json
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


class ClipStoreError(Exception):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ClipRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def config(self) -> dict:
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT * FROM clip_config WHERE id=1").fetchone())

    def update_config(
        self,
        *,
        enabled: bool,
        duration: float,
        auto_download: bool,
        directory: str,
        storage_limit: int,
        request_ttl_seconds: int = 30,
    ) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE clip_config SET enabled=?, duration=?, auto_download=?,
                directory=?, storage_limit=?, request_ttl_seconds=? WHERE id=1""",
                (
                    int(enabled),
                    duration,
                    int(auto_download),
                    directory,
                    storage_limit,
                    request_ttl_seconds,
                ),
            )

    def enqueue(
        self,
        *,
        request_key: str,
        broadcaster_id: str,
        stream_id: str,
        session_id: int,
        title: str,
        duration: float,
        storage_root: str,
        storage_limit: int,
        auto_download: bool,
        request_ttl_seconds: int = 30,
        requested_at: str | None = None,
        queue_limit: int = 20,
    ) -> dict:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM clips WHERE request_key=?", (request_key,)
            ).fetchone()
            if existing:
                if (
                    existing["broadcaster_id"],
                    existing["stream_id"],
                    existing["requested_title"],
                    existing["requested_duration"],
                ) != (broadcaster_id, stream_id, title, duration):
                    raise ClipStoreError("idempotency_conflict")
                return dict(existing)
            queued = db.execute(
                """SELECT COUNT(*) FROM clips WHERE origin='TWITCH_OFFICIAL' AND (
                state IN ('REQUESTED','CREATING','DOWNLOADING')
                OR (state='WAITING_TWITCH' AND (metadata_ready=0 OR download_requested=1)))"""
            ).fetchone()[0]
            if queued >= queue_limit:
                raise ClipStoreError("queue_full")
            latest = db.execute(
                "SELECT requested_at FROM clips WHERE origin='TWITCH_OFFICIAL' ORDER BY requested_at DESC LIMIT 1"
            ).fetchone()
            if latest and datetime.fromisoformat(latest[0]) > datetime.now(
                timezone.utc
            ) - timedelta(seconds=15):
                raise ClipStoreError("cooldown")
            identifier = uuid.uuid4().hex
            db.execute(
                """INSERT INTO clips(id,request_key,broadcaster_id,stream_id,session_id,title,requested_title,
                requested_duration,origin,requested_at,state,storage_root,storage_limit,download_requested,request_ttl_seconds)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    identifier,
                    request_key,
                    broadcaster_id,
                    stream_id,
                    session_id,
                    title,
                    title,
                    duration,
                    "TWITCH_OFFICIAL",
                    requested_at or utc_now(),
                    "REQUESTED",
                    storage_root,
                    storage_limit,
                    int(auto_download),
                    request_ttl_seconds,
                ),
            )
            return dict(db.execute("SELECT * FROM clips WHERE id=?", (identifier,)).fetchone())

    def get(self, clip_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
            return dict(row) if row else None

    def by_request_key(self, request_key: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM clips WHERE request_key=?", (request_key,)).fetchone()
            return dict(row) if row else None

    def list(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(r)
                for r in db.execute("SELECT * FROM clips ORDER BY requested_at DESC LIMIT 200")
            ]

    def pending(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT * FROM clips WHERE origin='TWITCH_OFFICIAL' AND
                (state='REQUESTED' OR (state='WAITING_TWITCH' AND
                (metadata_ready=0 OR download_requested=1))) ORDER BY requested_at LIMIT 1"""
            ).fetchone()
            return dict(row) if row else None

    def transition(self, clip_id: str, state: str, *, expected: tuple[str, ...], **fields) -> bool:
        allowed = {
            "twitch_id",
            "actual_duration",
            "twitch_created_at",
            "relative_path",
            "file_size",
            "error_category",
            "last_attempt_at",
            "approval",
            "title",
            "metadata_ready",
            "download_requested",
        }
        if not fields.keys() <= allowed or not expected:
            raise ValueError("invalid transition fields")
        columns = ["state=?"] + [f"{key}=?" for key in fields]
        placeholders = ",".join("?" for _ in expected)
        values = [state, *fields.values(), clip_id, *expected]
        with closing(self._connect()) as db, db:
            return (
                db.execute(
                    f"UPDATE clips SET {','.join(columns)} WHERE id=? AND state IN ({placeholders})",
                    values,
                ).rowcount
                == 1
            )

    def approval(self, clip_id: str, approval: str) -> bool:
        if approval not in {"APPROVED", "REJECTED"}:
            raise ValueError("invalid approval")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT approval FROM clips WHERE id=? AND state='READY'", (clip_id,)
            ).fetchone()
            changed = (
                db.execute(
                    "UPDATE clips SET approval=? WHERE id=? AND state='READY'", (approval, clip_id)
                ).rowcount
                == 1
            )
            if changed and previous and previous[0] != approval:
                candidate = db.execute(
                    "SELECT score,confidence_json,reasons_json,assessment_version FROM score_automation_candidates WHERE job_id=?",
                    (clip_id,),
                ).fetchone()
                if not candidate:
                    vod = db.execute(
                        "SELECT vod_metadata FROM clips WHERE id=?", (clip_id,)
                    ).fetchone()
                    if vod and vod[0]:
                        value = json.loads(vod[0])
                        candidate = (
                            value["score"],
                            json.dumps(value["signal_confidence"]),
                            json.dumps(value["reasons"]),
                            value["assessment_version"],
                        )
                if candidate and candidate[3] == "highlights-1":
                    db.execute(
                        "INSERT INTO highlight_reviews(clip_id,assessment_version,highlight_score,confidence_json,reasons_json,decision,reviewed_at) VALUES(?,?,?,?,?,?,?)",
                        (
                            clip_id,
                            candidate[3],
                            candidate[0],
                            candidate[1],
                            candidate[2],
                            approval,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    db.execute(
                        "DELETE FROM highlight_reviews WHERE id IN (SELECT id FROM highlight_reviews ORDER BY id DESC LIMIT -1 OFFSET 10000)"
                    )
            return changed

    def request_download(self, clip_id: str) -> bool:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            queued = db.execute(
                """SELECT COUNT(*) FROM clips WHERE origin='TWITCH_OFFICIAL' AND (
                state IN ('REQUESTED','CREATING','DOWNLOADING')
                OR (state='WAITING_TWITCH' AND (metadata_ready=0 OR download_requested=1)))"""
            ).fetchone()[0]
            if queued >= 20:
                return False
            return (
                db.execute(
                    """UPDATE clips SET state='WAITING_TWITCH',download_requested=1,
                    error_category=NULL,last_attempt_at=NULL
                WHERE id=? AND twitch_id IS NOT NULL AND
                (state='FAILED' OR (state='WAITING_TWITCH' AND metadata_ready=1 AND download_requested=0))""",
                    (clip_id,),
                ).rowcount
                == 1
            )

    def inflight_downloads(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row) for row in db.execute("SELECT * FROM clips WHERE state='DOWNLOADING'")
            ]

    def recover(self) -> None:
        with closing(self._connect()) as db, db:
            # No ID means the create POST may have succeeded: never replay it.
            db.execute(
                "UPDATE clips SET state='UNKNOWN_OUTCOME', error_category='uncertain_create' WHERE state='CREATING' AND twitch_id IS NULL"
            )
            db.execute(
                "UPDATE clips SET state='WAITING_TWITCH' WHERE state='CREATING' AND twitch_id IS NOT NULL"
            )
            db.execute(
                "UPDATE clips SET state='WAITING_TWITCH', error_category='interrupted_download' WHERE state='DOWNLOADING' AND twitch_id IS NOT NULL"
            )
