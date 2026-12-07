"""Persistent, additive memory for human reviews and optional local models."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from volleycuts.learning.features import (
    CATEGORY_VALUES,
    FEATURE_VERSION,
    snapshot_from_metadata,
)

MINIMUM = {"approved": 8, "rejected": 8, "vods": 3}


class LearningError(Exception):
    """A review or model operation that cannot be completed safely."""

    def __init__(self, category: str, message: str = ""):
        super().__init__(category)
        self.category = category
        self.message = message or category


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value, default):
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _optional_int(value):
    return value if type(value) is int else None


def _bounded_offset(value, duration):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise LearningError("invalid_rally_offset")
    value = float(value)
    if value < 0 or (duration is not None and value > float(duration) + 0.001):
        raise LearningError("invalid_rally_offset")
    return value


class LearningRepository:
    def __init__(self, path):
        self.path = path

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    # ------------------------------------------------------------------ reviews
    @staticmethod
    def _source(origin):
        return "VOD" if origin in {"VOD_LOCAL", "VOD_TWITCH"} else "LIVE"

    def _evidence(self, db, clip):
        """Return only evidence that was really observed for this clip."""
        source = self._source(clip.get("origin"))
        metadata = _json(clip.get("vod_metadata"), {})
        if not isinstance(metadata, dict):
            metadata = {}
        if source == "VOD" and metadata:
            snapshot = snapshot_from_metadata(metadata)
            return {
                "snapshot": snapshot,
                "source": "VOD",
                "job_id": metadata.get("job_id"),
                "vod_id": metadata.get("vod_id"),
                "profile_id": metadata.get("profile_id"),
                "profile": metadata.get("profile"),
            }
        candidate = db.execute(
            """SELECT score,confidence_json,reasons_json,assessment_version
            FROM score_automation_candidates WHERE job_id=?""",
            (clip["id"],),
        ).fetchone()
        value = dict(candidate) if candidate else {}
        snapshot = snapshot_from_metadata(
            {
                "score": value.get("score", 0),
                "signal_confidence": _json(value.get("confidence_json"), None),
                "reasons": _json(value.get("reasons_json"), []),
                "assessment_version": value.get("assessment_version") or "highlights-1",
            }
        )
        return {
            "snapshot": snapshot,
            "source": self._source(clip.get("origin")),
            "job_id": clip.get("stream_id") if not candidate else clip["id"],
            "vod_id": None,
            "profile_id": None,
            "profile": None,
        }

    def record_review(
        self,
        clip_id,
        decision,
        *,
        rating=None,
        categories=None,
        notes=None,
        missed_rally_offset=None,
    ):
        """Create or correct the single learning example owned by a clip."""
        if decision not in {"APPROVED", "REJECTED"}:
            raise LearningError("invalid_decision")
        if rating is not None and (
            type(rating) is not int or not 1 <= rating <= 5
        ):
            raise LearningError("invalid_rating")
        if categories is not None:
            if (
                not isinstance(categories, (list, tuple))
                or len(categories) > len(CATEGORY_VALUES)
                or any(value not in CATEGORY_VALUES for value in categories)
            ):
                raise LearningError("invalid_categories")
            categories = list(dict.fromkeys(categories))
        if notes is not None and (
            not isinstance(notes, str) or len(notes) > 500
        ):
            raise LearningError("invalid_notes")
        if notes is not None:
            notes = notes.strip() or None

        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            clip = db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
            if not clip or clip["state"] != "READY":
                raise LearningError("clip_unavailable")
            clip = dict(clip)
            evidence = self._evidence(db, clip)
            snapshot = evidence["snapshot"]
            existing = db.execute(
                "SELECT * FROM learning_examples WHERE clip_id=?", (clip_id,)
            ).fetchone()
            previous = dict(existing) if existing else None

            def current():
                # The write is not committed yet, so read it through the same connection.
                return self._example(
                    db.execute(
                        "SELECT * FROM learning_examples WHERE clip_id=?", (clip_id,)
                    ).fetchone()
                )

            now = utc_now()
            new_rating = rating if rating is not None else (previous or {}).get("rating")
            new_categories = (
                categories
                if categories is not None
                else _json((previous or {}).get("categories_json"), [])
            )
            new_notes = notes if notes is not None else (previous or {}).get("notes")
            new_missed = (
                _bounded_offset(missed_rally_offset, clip.get("requested_duration"))
                if missed_rally_offset is not None
                else (previous or {}).get("missed_rally_offset")
            )
            fields = (
                evidence["job_id"],
                evidence["vod_id"],
                evidence["source"],
                evidence["profile_id"],
                json.dumps(evidence["profile"], sort_keys=True)
                if evidence["profile"]
                else None,
                snapshot["classifier_version"],
                snapshot["feature_version"],
                snapshot["original_score"],
                json.dumps(snapshot["reasons"], ensure_ascii=False),
                json.dumps(snapshot["signals"], sort_keys=True),
                snapshot["activity_start"],
                snapshot["activity_duration"],
                1 if snapshot["activity_truncated"] else 0,
                json.dumps(snapshot["confidence"], sort_keys=True),
                decision,
                new_rating,
                json.dumps(new_categories, ensure_ascii=False),
                new_notes,
                new_missed,
            )
            if previous is None:
                db.execute(
                    """INSERT INTO learning_examples(
                    clip_id,job_id,vod_id,source,profile_id,profile_snapshot_json,
                    classifier_version,feature_version,original_score,original_reasons_json,
                    signals_json,activity_start,activity_duration,activity_truncated,
                    confidence_json,decision,rating,categories_json,notes,missed_rally_offset,
                    revision,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                    (clip_id, *fields, now, now),
                )
                return current()

            changed = (
                previous["decision"] != decision
                or previous["rating"] != new_rating
                or _json(previous["categories_json"], []) != new_categories
                or previous["notes"] != new_notes
                or previous["missed_rally_offset"] != new_missed
            )
            if not changed:
                return current()
            revision = int(previous["revision"]) + 1
            db.execute(
                """INSERT INTO learning_example_revisions(
                clip_id,revision,snapshot_json,decision,changed_at) VALUES(?,?,?,?,?)""",
                (
                    clip_id,
                    previous["revision"],
                    json.dumps(previous, default=str, sort_keys=True),
                    previous["decision"],
                    now,
                ),
            )
            db.execute(
                """UPDATE learning_examples SET job_id=?,vod_id=?,source=?,profile_id=?,
                profile_snapshot_json=?,classifier_version=?,feature_version=?,original_score=?,
                original_reasons_json=?,signals_json=?,activity_start=?,activity_duration=?,
                activity_truncated=?,confidence_json=?,decision=?,rating=?,categories_json=?,
                notes=?,missed_rally_offset=?,revision=?,updated_at=? WHERE clip_id=?""",
                (*fields, revision, now, clip_id),
            )
            if new_missed is not None and (
                previous["missed_rally_offset"] != new_missed
            ):
                db.execute(
                    """INSERT INTO rally_annotations(clip_id,offset_seconds,kind,note,created_at)
                    VALUES(?,?,?,?,?)""",
                    (clip_id, new_missed, "MISSED_RALLY", new_notes, now),
                )
            return current()

    def annotate_rally(self, clip_id, offset_seconds, *, kind="MISSED_RALLY", note=None):
        if kind not in {"MISSED_RALLY", "RALLY_START", "RALLY_END", "OTHER"}:
            raise LearningError("invalid_rally_kind")
        with closing(self._connect()) as db, db:
            clip = db.execute(
                "SELECT requested_duration FROM clips WHERE id=?", (clip_id,)
            ).fetchone()
            if not clip:
                raise LearningError("clip_unavailable")
            offset = _bounded_offset(offset_seconds, clip["requested_duration"])
            db.execute(
                """INSERT INTO rally_annotations(clip_id,offset_seconds,kind,note,created_at)
                VALUES(?,?,?,?,?)""",
                (clip_id, offset, kind, (note or "").strip()[:300] or None, utc_now()),
            )
        return {
            "clip_id": clip_id,
            "offset_seconds": offset,
            "kind": kind,
            "note": note,
        }

    @staticmethod
    def _example(row):
        if row is None:
            return None
        value = dict(row)
        for key, default in (
            ("original_reasons_json", []),
            ("signals_json", {}),
            ("confidence_json", {}),
            ("categories_json", []),
            ("profile_snapshot_json", None),
        ):
            value[key.removesuffix("_json")] = _json(value.pop(key), default)
        value["activity_truncated"] = bool(value.get("activity_truncated"))
        return value

    def by_clip(self, clip_id):
        with closing(self._connect()) as db:
            return self._example(
                db.execute(
                    "SELECT * FROM learning_examples WHERE clip_id=?", (clip_id,)
                ).fetchone()
            )

    def examples_for(self, clip_ids):
        if not clip_ids:
            return {}
        placeholders = ",".join("?" for _ in clip_ids)
        with closing(self._connect()) as db:
            return {
                row["clip_id"]: self._example(row)
                for row in db.execute(
                    f"SELECT * FROM learning_examples WHERE clip_id IN ({placeholders})",
                    list(clip_ids),
                )
            }

    def history(self, limit=50):
        with closing(self._connect()) as db:
            return [
                self._example(row)
                for row in db.execute(
                    "SELECT * FROM learning_examples ORDER BY updated_at DESC LIMIT ?",
                    (max(1, min(int(limit), 200)),),
                )
            ]

    def eligible_examples(self):
        """Only VOD observations with the versioned feature contract are trainable."""
        with closing(self._connect()) as db:
            return [
                self._example(row)
                for row in db.execute(
                    """SELECT * FROM learning_examples WHERE source='VOD'
                    AND vod_id IS NOT NULL AND feature_version>=?
                    ORDER BY vod_id,created_at,clip_id""",
                    (FEATURE_VERSION,),
                )
            ]

    def readiness(self):
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT
                SUM(decision='APPROVED') AS approved,
                SUM(decision='REJECTED') AS rejected,
                COUNT(DISTINCT CASE WHEN source='VOD' AND vod_id IS NOT NULL
                    AND feature_version>=? THEN vod_id END) AS vods
                FROM learning_examples WHERE source='VOD' AND vod_id IS NOT NULL
                AND feature_version>=?""",
                (FEATURE_VERSION, FEATURE_VERSION),
            ).fetchone()
        approved = int(row["approved"] or 0)
        rejected = int(row["rejected"] or 0)
        vods = int(row["vods"] or 0)
        return {
            "approved": approved,
            "rejected": rejected,
            "vods": vods,
            "minimum": dict(MINIMUM),
            "ready": approved >= MINIMUM["approved"]
            and rejected >= MINIMUM["rejected"]
            and vods >= MINIMUM["vods"],
            "missing": {
                "approved": max(0, MINIMUM["approved"] - approved),
                "rejected": max(0, MINIMUM["rejected"] - rejected),
                "vods": max(0, MINIMUM["vods"] - vods),
            },
        }

    def stats(self):
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT COUNT(*) AS total,
                SUM(decision='APPROVED') AS approved,
                SUM(decision='REJECTED') AS rejected,
                COUNT(DISTINCT vod_id) AS vods,
                SUM(feature_version<?) AS legacy,
                SUM(source='LIVE') AS live,
                SUM(rating IS NOT NULL) AS rated,
                MAX(updated_at) AS updated_at
                FROM learning_examples""",
                (FEATURE_VERSION,),
            ).fetchone()
        return {
            key: (row[key] if key == "updated_at" else int(row[key] or 0))
            for key in row.keys()
        }

    def categories(self):
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT categories_json FROM learning_examples"
            ).fetchall()
        counts = {value: 0 for value in CATEGORY_VALUES}
        for row in rows:
            for value in _json(row[0], []):
                if value in counts:
                    counts[value] += 1
        return counts

    # ------------------------------------------------------------------- models
    @staticmethod
    def _model(row):
        if row is None:
            return None
        value = dict(row)
        value["params"] = _json(value.pop("params_json"), {})
        value["metrics"] = _json(value.pop("metrics_json"), {})
        return value

    def register_model(self, model):
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO learning_models(
                model_id,kind,version,params_json,metrics_json,status,created_at,notes)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    model["model_id"],
                    model.get("kind", "adaptive"),
                    model["version"],
                    json.dumps(model["params"], sort_keys=True, allow_nan=False),
                    json.dumps(model["metrics"], sort_keys=True, allow_nan=False),
                    "TRAINED",
                    model.get("created_at") or utc_now(),
                    model.get("notes"),
                ),
            )
        return self.model(model["model_id"])

    def model(self, model_id):
        with closing(self._connect()) as db:
            return self._model(
                db.execute(
                    "SELECT * FROM learning_models WHERE model_id=?", (model_id,)
                ).fetchone()
            )

    def latest_model(self):
        with closing(self._connect()) as db:
            return self._model(
                db.execute(
                    "SELECT * FROM learning_models ORDER BY created_at DESC,id DESC LIMIT 1"
                ).fetchone()
            )

    def models(self, limit=20):
        with closing(self._connect()) as db:
            return [
                self._model(row)
                for row in db.execute(
                    """SELECT * FROM learning_models
                    ORDER BY created_at DESC,id DESC LIMIT ?""",
                    (max(1, min(int(limit), 100)),),
                )
            ]

    def active_model(self):
        with closing(self._connect()) as db:
            return self._model(
                db.execute(
                    """SELECT m.* FROM learning_models m
                    JOIN learning_state s ON s.active_model_id=m.model_id WHERE s.id=1"""
                ).fetchone()
            )

    def state(self):
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM learning_state WHERE id=1").fetchone()
            return dict(row) if row else {"active_model_id": None, "updated_at": None}

    def activate_model(self, model_id):
        now = utc_now()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            target = db.execute(
                "SELECT * FROM learning_models WHERE model_id=?", (model_id,)
            ).fetchone()
            if target is None:
                raise LearningError("model_not_found")
            db.execute(
                """UPDATE learning_models SET status='RETIRED',retired_at=?
                WHERE status='ACTIVE' AND model_id<>?""",
                (now, model_id),
            )
            db.execute(
                """UPDATE learning_models SET status='ACTIVE',activated_at=?,
                retired_at=NULL WHERE model_id=?""",
                (now, model_id),
            )
            db.execute(
                """UPDATE learning_state SET active_model_id=?,updated_at=?,
                last_message=? WHERE id=1""",
                (model_id, now, "Modelo adaptativo ativado para as próximas análises VOD."),
            )
        return self.active_model()

    def revert_model(self):
        now = utc_now()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """UPDATE learning_models SET status='RETIRED',retired_at=?
                WHERE status='ACTIVE'""",
                (now,),
            )
            db.execute(
                """UPDATE learning_state SET active_model_id=NULL,updated_at=?,
                last_message=? WHERE id=1""",
                (now, "Modelo base restaurado. Nenhum clipe ou avaliação foi apagado."),
            )
        return self.state()

    def message(self, value):
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE learning_state SET last_message=?,updated_at=? WHERE id=1",
                (value, utc_now()),
            )
