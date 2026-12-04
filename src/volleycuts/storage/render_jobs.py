"""Persistent bounded queue for local capture renders in the shared clip library."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

from volleycuts.storage.clips import utc_now


ACTIVE_STATES = ("REQUESTED", "WAITING_MEDIA", "RESERVED", "RENDERING", "VALIDATING")


class RenderJobError(Exception):
    """Sanitized queue operation failure."""


class RenderJobRepository:
    def __init__(self, path: Path, storage_root: Path, storage_limit: int = 5368709120):
        self.path, self.storage_root, self.storage_limit = path, storage_root, storage_limit

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def enqueue(
        self,
        *,
        request_key: str,
        mode: str,
        window: dict,
        reservation_token: str,
        state: str,
        destination: dict | None = None,
    ) -> dict:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT j.*,c.storage_root,c.storage_limit FROM local_render_jobs j JOIN clips c ON c.id=j.id WHERE j.request_key=?",
                (request_key,),
            ).fetchone()
            if existing:
                expected = (
                    existing["mode"],
                    existing["broadcaster_id"],
                    existing["stream_id"],
                    existing["epoch"],
                    existing["timeline_group"],
                    existing["start_pts"],
                    existing["end_pts"],
                    existing["event_pts"],
                )
                actual = tuple(
                    window[key]
                    for key in (
                        "broadcaster_id",
                        "stream_id",
                        "epoch",
                        "timeline_group",
                        "start_pts",
                        "end_pts",
                        "event_pts",
                    )
                )
                if expected != (mode, *actual):
                    raise RenderJobError("idempotency_conflict")
                db.commit()
                return dict(existing)
            marks = ",".join("?" for _ in ACTIVE_STATES)
            count = db.execute(
                f"SELECT COUNT(*) FROM local_render_jobs WHERE state IN ({marks})", ACTIVE_STATES
            ).fetchone()[0]
            if count >= 5:
                raise RenderJobError("queue_full")
            config = dict(
                db.execute("SELECT * FROM local_clip_storage_config WHERE id=1").fetchone()
            )
            if destination is not None and any(
                config[key] != destination[key]
                for key in ("directory", "storage_limit", "min_free_bytes", "volume_serial")
            ):
                raise RenderJobError("local_storage_changed")
            root = config["directory"] or str(self.storage_root)
            limit = config["storage_limit"]
            serial = destination.get("verified_serial") if destination else config["volume_serial"]
            identifier = uuid.uuid4().hex
            now = utc_now()
            duration = window["end_pts"] - window["start_pts"]
            db.execute(
                """INSERT INTO clips(id,request_key,broadcaster_id,stream_id,title,requested_title,
                requested_duration,origin,requested_at,state,storage_root,storage_limit,
                download_requested,approval,capture_epoch,timeline_group,requested_start,requested_end)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    identifier,
                    "local:" + request_key,
                    window["broadcaster_id"],
                    window["stream_id"],
                    "Corte local",
                    "Corte local",
                    duration,
                    "LOCAL_CAPTURE",
                    now,
                    state,
                    root,
                    limit,
                    1,
                    "PENDING_REVIEW",
                    window["epoch"],
                    window["timeline_group"],
                    window["start_pts"],
                    window["end_pts"],
                ),
            )
            db.execute(
                """INSERT INTO local_render_jobs(id,request_key,mode,state,created_at,updated_at,
                broadcaster_id,stream_id,epoch,timeline_group,start_pts,end_pts,event_pts,
                reservation_token,segment_count,volume_serial,min_free_bytes)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    identifier,
                    request_key,
                    mode,
                    state,
                    now,
                    now,
                    window["broadcaster_id"],
                    window["stream_id"],
                    window["epoch"],
                    window["timeline_group"],
                    window["start_pts"],
                    window["end_pts"],
                    window["event_pts"],
                    reservation_token,
                    len(window["segments"]),
                    serial,
                    config["min_free_bytes"],
                ),
            )
            db.execute("UPDATE clips SET state=? WHERE id=?", (state, identifier))
            # Catch up media indexed between the initial lease and job insertion.
            # Future arrivals are pinned atomically by CaptureStore.record.
            leased = db.execute(
                """SELECT s.sequence,s.video_end FROM capture_reservation_segments rs
                JOIN capture_segments s ON s.id=rs.segment_id WHERE rs.token=?
                ORDER BY s.sequence DESC LIMIT 1""",
                (reservation_token,),
            ).fetchone()
            if leased and leased["video_end"] < window["end_pts"]:
                extra = db.execute(
                    """SELECT id,sequence,duration FROM capture_segments
                    WHERE epoch=? AND timeline_group=? AND stream_id=? AND broadcaster_id=?
                    AND sequence>? AND video_start<? AND retention_state='ACTIVE'
                    ORDER BY sequence""",
                    (
                        window["epoch"],
                        window["timeline_group"],
                        window["stream_id"],
                        window["broadcaster_id"],
                        leased["sequence"],
                        window["end_pts"],
                    ),
                ).fetchall()
                previous = leased["sequence"]
                for segment in extra:
                    if segment["sequence"] != previous + 1:
                        raise RenderJobError("window_unavailable")
                    db.execute(
                        "INSERT OR IGNORE INTO capture_reservation_segments(token,segment_id) VALUES(?,?)",
                        (reservation_token, segment["id"]),
                    )
                    previous = segment["sequence"]
                reserved = db.execute(
                    """SELECT COALESCE(SUM(s.duration),0) FROM capture_reservation_segments rs
                    JOIN capture_segments s ON s.id=rs.segment_id"""
                ).fetchone()[0]
                if reserved > 360:
                    raise RenderJobError("reservation_capacity")
            db.commit()
            return self.get(identifier)

    def get(self, identifier: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT j.*,c.storage_root,c.storage_limit FROM local_render_jobs j JOIN clips c ON c.id=j.id WHERE j.id=?",
                (identifier,),
            ).fetchone()
            return dict(row) if row else None

    def by_request_key(self, request_key: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT j.*,c.storage_root,c.storage_limit FROM local_render_jobs j JOIN clips c ON c.id=j.id WHERE j.request_key=?",
                (request_key,),
            ).fetchone()
            return dict(row) if row else None

    def list(self, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT j.*,c.storage_root,c.storage_limit FROM local_render_jobs j JOIN clips c ON c.id=j.id ORDER BY j.created_at DESC LIMIT ?",
                    (limit,),
                )
            ]

    def next(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT j.*,c.storage_root,c.storage_limit FROM local_render_jobs j JOIN clips c ON c.id=j.id WHERE j.state IN ('REQUESTED','WAITING_MEDIA',
                'RESERVED') ORDER BY j.created_at LIMIT 1"""
            ).fetchone()
            return dict(row) if row else None

    def active(self) -> list[dict]:
        marks = ",".join("?" for _ in ACTIVE_STATES)
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    f"SELECT j.*,c.storage_root,c.storage_limit FROM local_render_jobs j JOIN clips c ON c.id=j.id WHERE j.state IN ({marks})",
                    ACTIVE_STATES,
                )
            ]

    def update(self, identifier: str, state: str, *, expected: tuple[str, ...], **fields) -> bool:
        allowed = {
            "reservation_token",
            "error_category",
            "cancel_requested",
            "segment_count",
            "actual_start",
            "actual_end",
            "render_seconds",
        }
        if not fields.keys() <= allowed or not expected:
            raise ValueError("invalid render transition")
        marks = ",".join("?" for _ in expected)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            assignments = ["state=?", "updated_at=?"] + [f"{key}=?" for key in fields]
            cursor = db.execute(
                f"UPDATE local_render_jobs SET {','.join(assignments)}"
                + f" WHERE id=? AND state IN ({marks})",
                (state, utc_now(), *fields.values(), identifier, *expected),
            )
            if cursor.rowcount:
                db.execute(
                    f"UPDATE clips SET state=?,error_category=? WHERE id=? AND state IN ({marks})",
                    (state, fields.get("error_category"), identifier, *expected),
                )
            return cursor.rowcount == 1

    def finish(
        self,
        identifier: str,
        *,
        duration: float,
        size: int,
        width: int,
        height: int,
        render_seconds: float,
    ) -> bool:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                """UPDATE local_render_jobs SET state='READY',actual_start=start_pts,
                actual_end=start_pts+?,render_seconds=?,updated_at=?
                WHERE id=? AND state='VALIDATING' AND cancel_requested=0""",
                (duration, render_seconds, utc_now(), identifier),
            )
            if not cursor.rowcount:
                return False
            db.execute(
                """UPDATE clips SET state='READY',actual_duration=?,relative_path=?,file_size=?,
                error_category=NULL,actual_start=requested_start,actual_end=requested_start+?,
                video_codec='h264',audio_codec='aac',width=?,height=? WHERE id=?""",
                (
                    duration,
                    f"originals/{identifier}.mp4",
                    size,
                    duration,
                    width,
                    height,
                    identifier,
                ),
            )
            return True

    def begin_validation(
        self,
        identifier: str,
        *,
        duration: float,
        size: int,
        width: int,
        height: int,
        render_seconds: float,
    ) -> bool:
        """Persist validated output metadata before its atomic publication."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                """UPDATE local_render_jobs SET state='VALIDATING',actual_start=start_pts,
                actual_end=start_pts+?,render_seconds=?,rendered_duration=?,file_size=?,width=?,
                height=?,updated_at=? WHERE id=? AND state='RENDERING' AND cancel_requested=0""",
                (
                    duration,
                    render_seconds,
                    duration,
                    size,
                    width,
                    height,
                    utc_now(),
                    identifier,
                ),
            )
            if not cursor.rowcount:
                return False
            db.execute(
                """UPDATE clips SET state='VALIDATING',actual_duration=?,file_size=?,
                actual_start=requested_start,actual_end=requested_start+?,video_codec='h264',
                audio_codec='aac',width=?,height=? WHERE id=?""",
                (duration, size, duration, width, height, identifier),
            )
            return True

    def recover_ready(self, identifier: str) -> bool:
        """Adopt a fully validated and atomically published output after a crash."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT rendered_duration,file_size,width,height FROM local_render_jobs
                WHERE id=? AND state='VALIDATING' AND cancel_requested=0""",
                (identifier,),
            ).fetchone()
            if (
                row is None
                or row["rendered_duration"] is None
                or row["file_size"] is None
                or row["width"] is None
                or row["height"] is None
            ):
                return False
            cursor = db.execute(
                """UPDATE local_render_jobs SET state='READY',error_category=NULL,updated_at=?
                WHERE id=? AND state='VALIDATING' AND cancel_requested=0""",
                (utc_now(), identifier),
            )
            if not cursor.rowcount:
                return False
            db.execute(
                """UPDATE clips SET state='READY',relative_path=?,error_category=NULL
                WHERE id=?""",
                (f"originals/{identifier}.mp4", identifier),
            )
            return True

    def fail(self, identifier: str, category: str) -> bool:
        return self.update(identifier, "FAILED", expected=ACTIVE_STATES, error_category=category)

    def cancel(self, identifier: str) -> bool:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT state FROM local_render_jobs WHERE id=?", (identifier,)
            ).fetchone()
            if not row or row["state"] not in ACTIVE_STATES or row["state"] == "VALIDATING":
                return False
            state = row["state"]
            db.execute(
                "UPDATE local_render_jobs SET cancel_requested=1,updated_at=? WHERE id=?",
                (utc_now(), identifier),
            )
            if state in {"REQUESTED", "WAITING_MEDIA", "RESERVED"}:
                db.execute(
                    "UPDATE local_render_jobs SET state='CANCELLED',updated_at=? WHERE id=?",
                    (utc_now(), identifier),
                )
                db.execute("UPDATE clips SET state='CANCELLED' WHERE id=?", (identifier,))
            return True

    def recover(self) -> list[str]:
        """Fail interrupted renders; leave validated outputs available for adoption."""
        now = utc_now()
        marks = "?"
        with closing(self._connect()) as db, db:
            rows = [
                row[0]
                for row in db.execute(
                    f"SELECT id FROM local_render_jobs WHERE state IN ({marks})",
                    ("RENDERING",),
                )
            ]
            db.execute(
                f"UPDATE local_render_jobs SET state='FAILED',error_category='interrupted_render',updated_at=? WHERE state IN ({marks})",
                (now, "RENDERING"),
            )
            db.execute(
                f"UPDATE clips SET state='FAILED',error_category='interrupted_render' WHERE id IN ({','.join('?' for _ in rows)})",
                rows,
            ) if rows else None
            return rows
