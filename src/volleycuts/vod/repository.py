"""Bounded persistent VOD jobs, candidates and unified Library entries."""

from contextlib import closing
import json
from uuid import uuid4

from volleycuts.storage.clips import ClipRepository, utc_now
from volleycuts.vod.source import AnalysisError

ACTIVE = ("ANALYZING", "RANKING", "RENDERING")


class VodRepository(ClipRepository):
    def latest(self):
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM vod_jobs ORDER BY created_at DESC LIMIT 1").fetchone()
            return self._job(row) if row else None

    @staticmethod
    def _job(row):
        return {**json.loads(row["payload"]), "id": row["id"], "state": row["state"]}

    def job(self, identifier):
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM vod_jobs WHERE id=?", (identifier,)).fetchone()
            return self._job(row) if row else None

    def enqueue_job(self, fingerprint, payload, *, repeat=False):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM vod_jobs WHERE state IN (?,?,?)", ACTIVE).fetchone():
                raise AnalysisError("vod_busy")
            previous = db.execute(
                "SELECT * FROM vod_jobs WHERE fingerprint=? ORDER BY created_at DESC LIMIT 1",
                (fingerprint,),
            ).fetchone()
            if previous and not repeat:
                return self._job(previous), False
            # Explicit retention for analysis metadata, never for clips or source media.
            if db.execute("SELECT count(*) FROM vod_jobs").fetchone()[0] >= 100:
                raise AnalysisError("vod_history_limit")
            identifier = uuid4().hex
            now = utc_now()
            db.execute(
                "INSERT INTO vod_jobs VALUES(?,?,?,?,?,?)",
                (
                    identifier,
                    fingerprint,
                    "ANALYZING",
                    now,
                    now,
                    json.dumps(payload),
                ),
            )
            return {**payload, "id": identifier, "state": "ANALYZING"}, True

    def update_job(self, job):
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE vod_jobs SET state=?,updated_at=?,payload=? WHERE id=?",
                (
                    job["state"],
                    utc_now(),
                    json.dumps(job, allow_nan=False),
                    job["id"],
                ),
            )

    def add_candidate(self, job_id, candidate):
        with closing(self._connect()) as db, db:
            if (
                db.execute(
                    "SELECT count(*) FROM vod_candidates WHERE job_id=?", (job_id,)
                ).fetchone()[0]
                >= 10000
            ):
                raise AnalysisError("vod_candidate_limit")
            db.execute(
                "INSERT OR IGNORE INTO vod_candidates VALUES(?,?,?,?,?,?)",
                (
                    job_id,
                    candidate["id"],
                    candidate["score"],
                    candidate["start"],
                    candidate["end"],
                    json.dumps(candidate, allow_nan=False),
                ),
            )

    def candidates(self, job_id):
        with closing(self._connect()) as db:
            return [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT payload FROM vod_candidates WHERE job_id=? ORDER BY score DESC,start,id",
                    (job_id,),
                )
            ]

    def candidate_result(self, job_id, candidate):
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE vod_candidates SET payload=? WHERE job_id=? AND id=?",
                (
                    json.dumps(candidate),
                    job_id,
                    candidate["id"],
                ),
            )

    def create_clip(self, job, candidate):
        identifier = uuid4().hex
        evidence = {
            "job_id": job["id"],
            "vod_id": job.get("vod_id"),
            "profile_id": job.get("profile_id") or candidate.get("profile_id"),
            "profile": job.get("profile"),
            "start": candidate["start"],
            "score": candidate["score"],
            "original_score": candidate.get("original_score", candidate["score"]),
            "baseline_score": candidate.get("baseline_score", candidate["score"]),
            "adjustment": candidate.get("adjustment", 0),
            "model_reasons": candidate.get("model_reasons", []),
            "model_version": candidate.get("model_version")
            or (
                (job.get("learning_model") or {}).get("version")
                if isinstance(job.get("learning_model"), dict)
                else None
            ),
            "signal_confidence": candidate["confidence"],
            "reasons": candidate["reasons"],
            "signals": candidate.get("signals", {}),
            "activity_start": candidate.get("activity_start"),
            "activity_duration": candidate.get("activity_duration"),
            "activity_truncated": candidate.get("activity_truncated") is True,
            "feature_version": candidate.get("feature_version", 1),
            "previous": candidate.get("previous"),
            "current": candidate.get("current"),
            "assessment_version": candidate.get("assessment_version", "highlights-1"),
        }
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO clips(id,request_key,broadcaster_id,stream_id,title,
                requested_duration,origin,requested_at,state,storage_root,storage_limit,
                requested_start,requested_end,relative_path,vod_metadata,vod_volume_serial)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    identifier,
                    f"vod:{job['id']}:{candidate['id']}",
                    job.get("broadcaster_id", "local-authorized"),
                    job.get("vod_id"),
                    f"Candidato VOD · {candidate['score']}/100",
                    candidate["end"] - candidate["start"],
                    job.get("origin", "VOD_LOCAL"),
                    utc_now(),
                    "RENDERING",
                    job["root"],
                    job["storage_limit"],
                    candidate["start"],
                    candidate["end"],
                    f"originals/{identifier}.mp4",
                    json.dumps(evidence),
                    job["volume_serial"],
                ),
            )
        return identifier

    def finish_clip(self, identifier, validation):
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE clips SET state='READY',actual_start=requested_start,
                actual_end=requested_end,actual_duration=?,file_size=?,width=?,height=?,
                video_codec='h264',audio_codec='aac',error_category=NULL WHERE id=?""",
                (
                    validation["duration"],
                    validation["bytes"],
                    validation["width"],
                    validation["height"],
                    identifier,
                ),
            )

    def interrupted(self):
        with closing(self._connect()) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM clips WHERE origin IN ('VOD_LOCAL','VOD_TWITCH') AND state='RENDERING'"
                )
            ]

    def recover_jobs(self):
        with closing(self._connect()) as db, db:
            for row in db.execute(
                "SELECT * FROM vod_jobs WHERE state IN (?,?,?)", ACTIVE
            ).fetchall():
                job = self._job(row)
                job.update(state="INTERRUPTED", error="vod_interrupted")
                db.execute(
                    "UPDATE vod_jobs SET state=?,payload=? WHERE id=?",
                    (
                        job["state"],
                        json.dumps(job),
                        job["id"],
                    ),
                )

    def source_segment(self, job_id, sequence, evidence=None):
        with closing(self._connect()) as db, db:
            if evidence is not None:
                if not 0 <= sequence < 22000:
                    raise AnalysisError("vod_playlist_limit")
                db.execute(
                    "INSERT INTO vod_source_segments VALUES(?,?,?)",
                    (job_id, sequence, json.dumps(evidence, allow_nan=False)),
                )
            else:
                row = db.execute(
                    "SELECT evidence FROM vod_source_segments WHERE job_id=? AND sequence=?",
                    (job_id, sequence),
                ).fetchone()
                return json.loads(row[0]) if row else None

    def history_jobs(self):
        with closing(self._connect()) as db:
            return [
                self._job(row)
                for row in db.execute("SELECT * FROM vod_jobs ORDER BY created_at DESC LIMIT 100")
            ]
