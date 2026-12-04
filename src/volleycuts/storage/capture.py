"""Versioned capture settings, media index, retention and leases."""

import logging
import os
import math
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4


class CaptureStorageError(RuntimeError):
    """A storage operation could not complete safely."""


_PROCESS_INSTANCE_ID = uuid4().hex


def _windows_process_status(pid: int) -> tuple[str, str | None]:
    """Inspect a Windows process without sending it a signal."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    # SYNCHRONIZE and PROCESS_QUERY_LIMITED_INFORMATION are read-only rights.
    handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)
    if not handle:
        # ERROR_INVALID_PARAMETER means the PID does not identify a process.
        if ctypes.get_last_error() == 87:
            return "exited", None
        return "indeterminate", None

    try:
        wait_result = kernel32.WaitForSingleObject(handle, 0)
        if wait_result == 0:
            return "exited", None
        if wait_result != 0x102:
            return "indeterminate", None

        created, exited, kernel_time, user_time = (
            wintypes.FILETIME(),
            wintypes.FILETIME(),
            wintypes.FILETIME(),
            wintypes.FILETIME(),
        )
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            return "indeterminate", None
        created_at = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return "active", f"win:{created_at}"
    finally:
        kernel32.CloseHandle(handle)


def _posix_process_start(pid: int) -> str | None:
    """Return a PID-reuse-resistant process start token where the OS exposes one."""
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{pid}/stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()
            return f"linux:{fields[19]}"  # field 22 (starttime), after fields 1–2
        except (IndexError, OSError, UnicodeError):
            return None
    return None


def _process_status(pid: int) -> tuple[str, str | None]:
    """Return active/exited/indeterminate and a creation token without terminating it."""
    if pid <= 0:
        return "exited", None
    if os.name == "nt":
        return _windows_process_status(pid)
    if os.name != "posix":
        return "indeterminate", None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "exited", None
    except (PermissionError, OSError):
        return "indeterminate", None
    started = _posix_process_start(pid)
    if started is None:
        return "indeterminate", None
    return "active", started


def _current_process_start() -> str | None:
    state, started = _process_status(os.getpid())
    return started if state == "active" else None


_PROCESS_STARTED_AT = _current_process_start()


class CaptureStore:
    def __init__(self, database: Path):
        self.database = database
        self.owner_pid = os.getpid()
        self.owner_instance_id = _PROCESS_INSTANCE_ID
        self.owner_process_started_at = _PROCESS_STARTED_AT

    def _connect(self):
        connection = sqlite3.connect(self.database, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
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

    @staticmethod
    def _root_id(db, root_path: str | None):
        if not root_path:
            return None
        path = str(Path(root_path).resolve())
        db.execute(
            "INSERT OR IGNORE INTO capture_roots(directory,created_at) VALUES(?,?)",
            (path, datetime.now(timezone.utc).isoformat()),
        )
        return db.execute("SELECT id FROM capture_roots WHERE directory=?", (path,)).fetchone()[0]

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
        root_path: str | None = None,
        width: int | None = None,
        height: int | None = None,
        sample_rate: int | None = None,
        channels: int | None = None,
    ) -> dict:
        """Persist an observed segment and classify its relation to the prior epoch item."""
        signature = f"{video_codec}:{width or 0}x{height or 0}/{audio_codec}:{sample_rate or 0}:{channels or 0}"
        status, group = "CONTIGUOUS", epoch
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT id,timeline_status,timeline_group FROM capture_segments WHERE epoch=? AND sequence=?",
                (epoch, sequence),
            ).fetchone()
            if existing:
                db.commit()
                return {
                    "id": existing["id"],
                    "inserted": False,
                    "timeline_status": existing["timeline_status"],
                    "timeline_group": existing["timeline_group"],
                }
            root_id = self._root_id(db, root_path)
            previous = db.execute("SELECT * FROM capture_epochs WHERE epoch=?", (epoch,)).fetchone()
            gaps = overlaps = regressions = format_changes = 0
            if previous:
                group = previous["timeline_group"]
                if (previous["stream_id"], previous["broadcaster_id"]) != (
                    stream_id,
                    broadcaster_id,
                ):
                    status = "IDENTITY_CHANGE"
                    group = uuid4().hex
                    gaps += 1
                elif sequence != previous["last_sequence"] + 1:
                    status = "SEQUENCE_GAP"
                    group = uuid4().hex
                    gaps += 1
                elif (
                    video_start < previous["last_video_end"] - 0.1
                    or audio_start < previous["last_audio_end"] - 0.1
                ):
                    status = "PTS_RESET"
                    group = uuid4().hex
                    regressions += 1
                elif (
                    video_start - previous["last_video_end"] > 0.1
                    or audio_start - previous["last_audio_end"] > 0.1
                ):
                    status = "GAP"
                    group = uuid4().hex
                    gaps += 1
                elif (
                    video_start < previous["last_video_end"] - 0.001
                    or audio_start < previous["last_audio_end"] - 0.001
                ):
                    status = "OVERLAP"
                    group = uuid4().hex
                    overlaps += 1
                elif signature != previous["codec_signature"]:
                    status = "FORMAT_CHANGE"
                    group = uuid4().hex
                    format_changes += 1
                gaps += previous["gaps"]
                overlaps += previous["overlaps"]
                regressions += previous["regressions"]
                format_changes += previous["format_changes"]

            cursor = db.execute(
                """INSERT INTO capture_segments(stream_id,broadcaster_id,epoch,
                sequence,relative_path,size,video_codec,audio_codec,video_start,video_end,audio_start,
                audio_end,duration,integrity,observed_at,utc_start,monotonic_start,storage_root_id,
                timeline_status,timeline_group,width,height,sample_rate,channels)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
                    now,
                    utc_start,
                    monotonic_start,
                    root_id,
                    status,
                    group,
                    width,
                    height,
                    sample_rate,
                    channels,
                ),
            )
            segment_id = cursor.lastrowid
            # Pin arriving event media before retention can claim the new row,
            # including while its consumer is still behind another render.
            waiting = db.execute(
                """SELECT j.id,j.reservation_token FROM local_render_jobs j
                JOIN capture_reservations c ON c.token=j.reservation_token
                WHERE j.state IN ('WAITING_MEDIA','RESERVED') AND j.cancel_requested=0
                AND j.epoch=? AND j.timeline_group=? AND j.stream_id=? AND j.broadcaster_id=?
                AND j.start_pts<? AND j.end_pts>? AND c.expires_at>?
                AND c.owner_instance_id=? AND (
                    SELECT MAX(s.sequence) FROM capture_reservation_segments rs
                    JOIN capture_segments s ON s.id=rs.segment_id
                    WHERE rs.token=c.token)=?""",
                (
                    epoch,
                    group,
                    stream_id,
                    broadcaster_id,
                    video_end,
                    video_start,
                    now,
                    self.owner_instance_id,
                    sequence - 1,
                ),
            ).fetchall()
            for job in waiting:
                reserved = db.execute(
                    """SELECT COALESCE(SUM(s.duration),0) FROM capture_reservation_segments rs
                    JOIN capture_segments s ON s.id=rs.segment_id"""
                ).fetchone()[0]
                if reserved + duration > 360:
                    db.execute(
                        """UPDATE local_render_jobs SET state='FAILED',
                        error_category='reservation_capacity',updated_at=? WHERE id=?""",
                        (now, job["id"]),
                    )
                    db.execute(
                        "UPDATE clips SET state='FAILED',error_category='reservation_capacity' WHERE id=?",
                        (job["id"],),
                    )
                    db.execute(
                        "DELETE FROM capture_reservations WHERE token=?",
                        (job["reservation_token"],),
                    )
                else:
                    db.execute(
                        "INSERT OR IGNORE INTO capture_reservation_segments(token,segment_id) VALUES(?,?)",
                        (job["reservation_token"], segment_id),
                    )
            # Keep epoch state even after retention removes older segment rows.
            db.execute(
                """INSERT INTO capture_epochs(epoch,stream_id,broadcaster_id,last_sequence,
                last_video_end,last_audio_end,codec_signature,timeline_group,gaps,overlaps,
                regressions,format_changes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(epoch) DO UPDATE SET stream_id=excluded.stream_id,
                broadcaster_id=excluded.broadcaster_id,last_sequence=excluded.last_sequence,
                last_video_end=excluded.last_video_end,last_audio_end=excluded.last_audio_end,
                codec_signature=excluded.codec_signature,timeline_group=excluded.timeline_group,
                gaps=excluded.gaps,overlaps=excluded.overlaps,regressions=excluded.regressions,
                format_changes=excluded.format_changes""",
                (
                    epoch,
                    stream_id,
                    broadcaster_id,
                    sequence,
                    video_end,
                    audio_end,
                    signature,
                    group,
                    gaps,
                    overlaps,
                    regressions,
                    format_changes,
                ),
            )
            db.commit()
            return {
                "id": segment_id,
                "inserted": bool(cursor.rowcount),
                "timeline_status": status,
                "timeline_group": group,
            }

    def timeline_rows(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT stream_id,broadcaster_id,epoch,sequence,relative_path,size,
                    video_start,video_end,video_codec,audio_codec,timeline_group FROM capture_segments
                    WHERE retention_state='ACTIVE' ORDER BY id"""
                )
            ]

    def analysis_candidates(self, limit: int = 3) -> list[dict]:
        """Newest validated managed segments; callers acquire a lease before opening."""
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                JOIN capture_roots r ON r.id=s.storage_root_id
                WHERE s.retention_state='ACTIVE' AND s.integrity='decoded'
                AND s.timeline_group IS NOT NULL ORDER BY s.id DESC LIMIT ?""",
                (max(1, min(3, limit)),),
            ).fetchall()
            return [dict(row) for row in reversed(rows)]

    def segments(self, *, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id,stream_id,broadcaster_id,epoch,sequence,relative_path,size,
                    video_codec,audio_codec,video_start,video_end,audio_start,audio_end,duration,
                    integrity,observed_at,utc_start,monotonic_start,retention_state,timeline_status,
                    timeline_group,width,height,sample_rate,channels FROM capture_segments
                    ORDER BY id DESC LIMIT ?""",
                    (limit,),
                )
            ]

    def segment_paths(self, *, root_path: str | None = None) -> set[str]:
        with closing(self._connect()) as db:
            if root_path:
                root = str(Path(root_path).resolve())
                rows = db.execute(
                    """SELECT s.relative_path FROM capture_segments s
                    JOIN capture_roots r ON r.id=s.storage_root_id WHERE r.directory=?""",
                    (root,),
                )
            else:
                rows = db.execute("SELECT relative_path FROM capture_segments")
            return {row[0] for row in rows}

    def unresolved_segment_paths(self) -> set[str]:
        with closing(self._connect()) as db:
            return {
                row[0]
                for row in db.execute(
                    "SELECT relative_path FROM capture_segments WHERE storage_root_id IS NULL"
                )
            }

    def roots(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM capture_roots ORDER BY id")]

    def registered_segments_for_root(self, root_path: str) -> list[dict]:
        root = str(Path(root_path).resolve())
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                    JOIN capture_roots r ON r.id=s.storage_root_id
                    WHERE r.directory=? AND s.retention_state='ACTIVE'""",
                    (root,),
                )
            ]

    def claim_for_recovery(self, segment_id: int) -> bool:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                """UPDATE capture_segments SET retention_state='DELETE_PENDING'
                WHERE id=? AND retention_state='ACTIVE' AND NOT EXISTS (
                    SELECT 1 FROM capture_reservation_segments rs WHERE rs.segment_id=capture_segments.id
                )""",
                (segment_id,),
            )
            db.commit()
            return cursor.rowcount == 1

    def summary(self) -> dict:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(size),0),COALESCE(SUM(duration),0) FROM capture_segments WHERE retention_state='ACTIVE'"
            ).fetchone()
            reserved = db.execute(
                "SELECT COUNT(DISTINCT segment_id) FROM capture_reservation_segments"
            ).fetchone()[0]
            metrics = db.execute(
                "SELECT COALESCE(SUM(removed_segments),0),COALESCE(SUM(removed_bytes),0),COALESCE(SUM(removed_seconds),0) FROM capture_roots"
            ).fetchone()
            epochs = db.execute(
                "SELECT COALESCE(SUM(gaps),0),COALESCE(SUM(overlaps),0),COALESCE(SUM(regressions),0),COALESCE(SUM(format_changes),0) FROM capture_epochs"
            ).fetchone()
            return {
                "segments": row[0],
                "bytes": row[1],
                "seconds": max(0.0, row[2]),
                "reserved_segments": reserved,
                "removed_segments": metrics[0],
                "removed_bytes": metrics[1],
                "removed_seconds": max(0.0, metrics[2]),
                "gaps": epochs[0],
                "overlaps": epochs[1],
                "pts_resets": epochs[2],
                "format_changes": epochs[3],
            }

    def delete_expired_reservations(self) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as db, db:
            cursor = db.execute("DELETE FROM capture_reservations WHERE expires_at<=?", (now,))
            return cursor.rowcount

    def recover_reservations(self) -> int:
        """Clear expired leases and leases whose original owner is proven to have exited."""
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM capture_reservations WHERE expires_at<=?", (now,))
            owners = [
                dict(row)
                for row in db.execute(
                    """SELECT token,owner_pid,owner_instance_id,owner_process_started_at
                    FROM capture_reservations"""
                )
            ]
            stale = []
            for owner in owners:
                if (
                    owner["owner_pid"] == self.owner_pid
                    and owner["owner_instance_id"] == self.owner_instance_id
                ):
                    continue
                state, process_started_at = _process_status(owner["owner_pid"])
                if state == "exited" or (
                    state == "active"
                    and owner["owner_process_started_at"]
                    and process_started_at
                    and owner["owner_process_started_at"] != process_started_at
                ):
                    stale.append(owner["token"])
            removed = 0
            if stale:
                placeholders = ",".join("?" for _ in stale)
                removed = db.execute(
                    f"DELETE FROM capture_reservations WHERE token IN ({placeholders})",
                    stale,
                ).rowcount
            db.commit()
            return removed

    def reserve_segment(self, identifier: int) -> dict:
        """Pin exactly one decoded segment atomically with respect to retention."""
        now = datetime.now(timezone.utc)
        token = uuid4().hex
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM capture_reservations WHERE expires_at<=?", (now.isoformat(),))
            row = db.execute(
                """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                JOIN capture_roots r ON r.id=s.storage_root_id
                WHERE s.id=? AND s.retention_state='ACTIVE' AND s.integrity='decoded'""",
                (identifier,),
            ).fetchone()
            if not row:
                raise CaptureStorageError("segment_expired")
            if not row["timeline_group"] or not 0 < row["duration"] <= 6:
                raise CaptureStorageError("segment_invalid")
            count = db.execute("SELECT COUNT(*) FROM capture_reservations").fetchone()[0]
            seconds = db.execute(
                "SELECT COALESCE(SUM(s.duration),0) FROM capture_reservation_segments rs JOIN capture_segments s ON s.id=rs.segment_id"
            ).fetchone()[0]
            if count >= 8 or seconds + row["duration"] > 360:
                raise CaptureStorageError("reservation_capacity")
            db.execute(
                "INSERT INTO capture_reservations VALUES(?,?,?,?,?,?)",
                (
                    token,
                    now.isoformat(),
                    (now + timedelta(minutes=10)).isoformat(),
                    self.owner_pid,
                    self.owner_instance_id,
                    self.owner_process_started_at,
                ),
            )
            db.execute("INSERT INTO capture_reservation_segments VALUES(?,?)", (token, identifier))
        return {"token": token, "segments": [dict(row)]}

    def reserve_window(
        self, *, epoch: str, start: float, end: float, allow_partial_end: bool = False
    ) -> dict:
        if (
            not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (start, end))
            or end <= start
            or end - start > 180
        ):
            raise CaptureStorageError("invalid reservation window")
        now = datetime.now(timezone.utc)
        token = uuid4().hex
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM capture_reservations WHERE expires_at<=?", (now.isoformat(),))
            active = db.execute("SELECT COUNT(*) FROM capture_reservations").fetchone()[0]
            reserved_seconds = db.execute(
                """SELECT COALESCE(SUM(s.duration),0) FROM capture_reservation_segments rs
                JOIN capture_segments s ON s.id=rs.segment_id"""
            ).fetchone()[0]
            if active >= 8 or reserved_seconds + (end - start) > 360:
                raise CaptureStorageError("reservation_capacity")
            rows = db.execute(
                """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                LEFT JOIN capture_roots r ON r.id=s.storage_root_id
                WHERE s.epoch=? AND s.retention_state='ACTIVE' AND s.video_end>? AND s.video_start<?
                ORDER BY s.sequence""",
                (epoch, start, end),
            ).fetchall()
            # If the start falls between two indexed segments, include the
            # preceding segment so the existing continuity checks can validate
            # that boundary. Never extend beyond the retained outer edges.
            if rows and rows[0]["video_start"] > start:
                predecessor = db.execute(
                    """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                    LEFT JOIN capture_roots r ON r.id=s.storage_root_id
                    WHERE s.epoch=? AND s.sequence=? AND s.retention_state='ACTIVE'
                    AND s.video_end<=? ORDER BY s.sequence DESC LIMIT 1""",
                    (epoch, rows[0]["sequence"] - 1, start),
                ).fetchone()
                if predecessor and predecessor["video_start"] <= start:
                    rows = [predecessor, *rows]
            if (
                not rows
                or rows[0]["video_start"] > start
                or (not allow_partial_end and rows[-1]["video_end"] < end)
                or rows[-1]["video_end"] <= start
            ):
                logging.getLogger("volleycuts").warning(
                    "Capture window unavailable at retained boundary"
                )
                raise CaptureStorageError("window_unavailable")
            group = rows[0]["timeline_group"]
            if not group:
                raise CaptureStorageError("window_timeline_unresolved")
            if any(
                row["integrity"] != "decoded"
                or not row["video_codec"]
                or not row["audio_codec"]
                or row["audio_end"] <= row["audio_start"]
                or row["audio_start"] > row["video_start"] + 0.1
                or row["audio_end"] < row["video_end"] - 0.1
                or row["stream_id"] != rows[0]["stream_id"]
                or row["broadcaster_id"] != rows[0]["broadcaster_id"]
                for row in rows
            ):
                raise CaptureStorageError("window_media_invalid")
            for previous, current in zip(rows, rows[1:]):
                if (
                    current["sequence"] != previous["sequence"] + 1
                    or current["video_start"] - previous["video_end"] > 0.1
                    or current["video_start"] < previous["video_end"] - 0.1
                    or current["timeline_group"] != group
                    or current["video_codec"] != previous["video_codec"]
                    or current["audio_codec"] != previous["audio_codec"]
                ):
                    logging.getLogger("volleycuts").warning("Capture window crosses discontinuity")
                    raise CaptureStorageError("window_crosses_discontinuity")
            if any(row["storage_root_id"] is None for row in rows):
                raise CaptureStorageError("unresolved_storage_root")
            db.execute(
                """INSERT INTO capture_reservations(token,created_at,expires_at,owner_pid,
                owner_instance_id,owner_process_started_at) VALUES(?,?,?,?,?,?)""",
                (
                    token,
                    now.isoformat(),
                    (now + timedelta(minutes=10)).isoformat(),
                    self.owner_pid,
                    self.owner_instance_id,
                    self.owner_process_started_at,
                ),
            )
            db.executemany(
                "INSERT INTO capture_reservation_segments(token,segment_id) VALUES(?,?)",
                [(token, row["id"]) for row in rows],
            )
            db.commit()
        return {"token": token, "segments": [dict(row) for row in rows]}

    def reservation_segments(self, token: str) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT s.*,r.directory AS root_directory FROM capture_reservations c
                    JOIN capture_reservation_segments rs ON rs.token=c.token
                    JOIN capture_segments s ON s.id=rs.segment_id
                    JOIN capture_roots r ON r.id=s.storage_root_id
                    WHERE c.token=? AND c.expires_at>? AND s.retention_state='ACTIVE'
                    ORDER BY s.sequence""",
                    (token, datetime.now(timezone.utc).isoformat()),
                )
            ]

    def renew_reservation(self, token: str, *, ttl_seconds: int = 600) -> bool:
        if not 30 <= ttl_seconds <= 900:
            raise CaptureStorageError("invalid reservation lifetime")
        now = datetime.now(timezone.utc)
        with closing(self._connect()) as db, db:
            return (
                db.execute(
                    """UPDATE capture_reservations SET expires_at=?,owner_pid=?,owner_instance_id=?,
                owner_process_started_at=? WHERE token=? AND expires_at>? AND owner_instance_id=?""",
                    (
                        (now + timedelta(seconds=ttl_seconds)).isoformat(),
                        self.owner_pid,
                        self.owner_instance_id,
                        self.owner_process_started_at,
                        token,
                        now.isoformat(),
                        self.owner_instance_id,
                    ),
                ).rowcount
                == 1
            )

    def extend_reservation(self, token: str, *, end: float) -> list[dict]:
        """Extend an existing lease only over the same continuous group and identity."""
        if not isinstance(end, (int, float)) or not math.isfinite(end):
            raise CaptureStorageError("invalid reservation window")
        now = datetime.now(timezone.utc)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            lease = db.execute(
                """SELECT * FROM capture_reservations WHERE token=? AND expires_at>? 
                AND owner_instance_id=?""",
                (token, now.isoformat(), self.owner_instance_id),
            ).fetchone()
            if not lease:
                db.rollback()
                raise CaptureStorageError("reservation_lost")
            rows = db.execute(
                """SELECT s.*,r.directory AS root_directory FROM capture_reservation_segments rs
                JOIN capture_segments s ON s.id=rs.segment_id JOIN capture_roots r ON r.id=s.storage_root_id
                WHERE rs.token=? ORDER BY s.sequence""",
                (token,),
            ).fetchall()
            if not rows:
                db.rollback()
                raise CaptureStorageError("reservation_lost")
            last = rows[-1]
            if end - rows[0]["video_start"] > 180:
                db.rollback()
                raise CaptureStorageError("invalid reservation window")
            reserved_seconds = db.execute(
                """SELECT COALESCE(SUM(s.duration),0) FROM capture_reservation_segments rs
                JOIN capture_segments s ON s.id=rs.segment_id"""
            ).fetchone()[0]
            candidates = db.execute(
                """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                JOIN capture_roots r ON r.id=s.storage_root_id
                WHERE s.epoch=? AND s.sequence>? AND s.video_start<? AND s.retention_state='ACTIVE'
                ORDER BY s.sequence""",
                (last["epoch"], last["sequence"], end),
            ).fetchall()
            previous = last
            added = []
            for current in candidates:
                if (
                    current["sequence"] != previous["sequence"] + 1
                    or current["stream_id"] != last["stream_id"]
                    or current["broadcaster_id"] != last["broadcaster_id"]
                    or current["epoch"] != last["epoch"]
                    or current["timeline_group"] != last["timeline_group"]
                    or current["video_start"] - previous["video_end"] > 0.1
                    or current["video_start"] < previous["video_end"] - 0.1
                    or current["video_codec"] != last["video_codec"]
                    or current["audio_codec"] != last["audio_codec"]
                    or current["integrity"] != "decoded"
                    or current["audio_start"] > current["video_start"] + 0.1
                    or current["audio_end"] < current["video_end"] - 0.1
                ):
                    db.rollback()
                    raise CaptureStorageError("window_crosses_discontinuity")
                db.execute(
                    "INSERT INTO capture_reservation_segments(token,segment_id) VALUES(?,?)",
                    (token, current["id"]),
                )
                added.append(dict(current))
                previous = current
            if reserved_seconds + sum(row["duration"] for row in added) > 360:
                db.rollback()
                raise CaptureStorageError("reservation_capacity")
            db.commit()
            return [dict(row) for row in rows] + added

    def release_reservation(self, token: str) -> bool:
        with closing(self._connect()) as db, db:
            cursor = db.execute("DELETE FROM capture_reservations WHERE token=?", (token,))
            return cursor.rowcount == 1

    def claim_oldest_eligible(self) -> dict | None:
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM capture_reservations WHERE expires_at<=?", (now,))
            row = db.execute(
                """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                JOIN capture_roots r ON r.id=s.storage_root_id
                WHERE s.retention_state='ACTIVE' AND NOT EXISTS (
                    SELECT 1 FROM capture_reservation_segments rs WHERE rs.segment_id=s.id
                ) ORDER BY s.observed_at,s.id LIMIT 1"""
            ).fetchone()
            if not row:
                db.commit()
                return None
            db.execute(
                "UPDATE capture_segments SET retention_state='DELETE_PENDING' WHERE id=?",
                (row["id"],),
            )
            db.commit()
            return dict(row)

    def pending_deletions(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT s.*,r.directory AS root_directory FROM capture_segments s
                    JOIN capture_roots r ON r.id=s.storage_root_id
                    WHERE s.retention_state='DELETE_PENDING'"""
                )
            ]

    def restore_active(self, segment_id: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE capture_segments SET retention_state='ACTIVE' WHERE id=? AND retention_state='DELETE_PENDING'",
                (segment_id,),
            )

    def finalize_removal(self, segment_id: int) -> bool:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT s.size,s.duration,s.storage_root_id FROM capture_segments s
                WHERE s.id=? AND s.retention_state='DELETE_PENDING'""",
                (segment_id,),
            ).fetchone()
            if not row:
                db.commit()
                return False
            db.execute(
                """UPDATE capture_roots SET removed_segments=removed_segments+1,
                removed_bytes=removed_bytes+?,removed_seconds=removed_seconds+? WHERE id=?""",
                (row["size"], row["duration"], row["storage_root_id"]),
            )
            db.execute("DELETE FROM capture_segments WHERE id=?", (segment_id,))
            db.commit()
            return True

    def retain(self, *, max_seconds: float, max_bytes: int, remove) -> dict:
        removed = []
        while True:
            summary = self.summary()
            if summary["bytes"] <= max_bytes and summary["seconds"] <= max_seconds:
                return {"removed": removed, "blocked": False}
            candidate = self.claim_oldest_eligible()
            if candidate is None:
                return {"removed": removed, "blocked": True}
            try:
                remove(candidate)
            except BaseException:
                self.restore_active(candidate["id"])
                raise
            self.finalize_removal(candidate["id"])
            removed.append(candidate)

    def timeline_stats(self) -> dict:
        """Return the longest genuinely continuous media window across timeline groups."""
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT epoch,sequence,video_start,video_end,video_codec,audio_codec,timeline_group
                FROM capture_segments WHERE retention_state='ACTIVE' AND timeline_group IS NOT NULL
                ORDER BY timeline_group,sequence"""
            ).fetchall()
        best = 0.0
        start = end = None
        previous = None
        for row in rows:
            contiguous = bool(
                previous
                and previous["timeline_group"] == row["timeline_group"]
                and previous["epoch"] == row["epoch"]
                and row["sequence"] == previous["sequence"] + 1
                and -0.1 <= row["video_start"] - previous["video_end"] <= 0.1
                and row["video_codec"] == previous["video_codec"]
                and row["audio_codec"] == previous["audio_codec"]
            )
            if not contiguous:
                start = row["video_start"]
            end = row["video_end"]
            best = max(best, end - start)
            previous = row
        return {"continuous_seconds": max(0.0, best)}
