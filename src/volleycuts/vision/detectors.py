"""Conservative temporal score changes and configured color markers."""

import hashlib
import logging
import math

from volleycuts.vision.models import Frame, Profile, VisualEvent

VERSION = "vision-1.0"
# H06.3: the observed 3-FPS animation obscured the score for ~2.33 s.
# Measured from the last valid score, this permits it while bounding ambiguity.
SCORE_OBSERVATION_GRACE_SECONDS = 3.0
LOGGER = logging.getLogger("volleycuts")


class VisualDetector:
    def __init__(self, profile: Profile):
        self.profile = profile
        self.context = None
        self.last_pts = None
        self.last_valid_score_pts = None
        self.baseline = None
        self.pending = None
        self.pending_count = 0
        self.pending_pts = None
        self.pending_confidence = 1.0
        self.missing = 0
        self.markers = {}

    def _event(self, frame, kind, pts, confidence, evidence):
        seed = repr((kind, frame.context, round(pts, 6), VERSION, evidence))
        return VisualEvent(
            id=hashlib.sha256(seed.encode()).hexdigest()[:32],
            type=kind,
            broadcaster_id=frame.broadcaster_id,
            stream_id=frame.stream_id,
            epoch=frame.epoch,
            timeline_group=frame.timeline_group,
            pts=pts,
            confidence=confidence,
            source="vision.score" if kind == "SCORE_CHANGED" else "vision.marker",
            detector_version=VERSION,
            evidence={"profile_id": self.profile.id, **evidence},
        )

    def observe(self, frame: Frame, observations: list[dict]) -> list[VisualEvent]:
        if not math.isfinite(frame.pts):
            return []
        if self.context != frame.context or (
            self.last_pts is not None and frame.pts - self.last_pts > 3
        ):
            if self.baseline is not None:
                LOGGER.info("Vision score reference reset by context")
            self.context = frame.context
            self.last_pts = None
            self.last_valid_score_pts = None
            self.baseline = self.pending = None
            self.pending_count = self.missing = 0
            self.markers.clear()
        if self.last_pts is not None and frame.pts <= self.last_pts:
            return []
        self.last_pts = frame.pts
        if (
            self.last_valid_score_pts is not None
            and frame.pts - self.last_valid_score_pts > SCORE_OBSERVATION_GRACE_SECONDS
        ):
            if self.baseline is not None:
                LOGGER.info("Vision score reference expired")
            self.baseline = self.pending = None
            self.pending_count = 0
            self.last_valid_score_pts = None
        by_id = {o["id"]: o for o in observations}
        score, confidence = [], 1.0
        for role in ("score_a", "score_b"):
            region = next((r for r in self.profile.regions if r.role == role), None)
            value = by_id.get(region.id, {}) if region else {}
            number = value.get("value")
            if (
                not region
                or type(number) is not int
                or not value.get("accepted")
                or not region.minimum <= number <= region.maximum
                or value.get("confidence", 0) < self.profile.minimum_confidence
            ):
                score = []
                break
            score.append(number)
            confidence = min(confidence, value["confidence"])
        events = []
        if len(score) != 2:
            self.pending, self.pending_count = None, 0
            self.missing += 1
        else:
            if self.missing and self.baseline is not None:
                LOGGER.info("Vision score reference resumed")
            self.missing = 0
            self.last_valid_score_pts = frame.pts
            score = tuple(score)
            if score != self.pending:
                self.pending, self.pending_count = score, 1
                self.pending_pts, self.pending_confidence = frame.pts, confidence
            else:
                self.pending_count += 1
                self.pending_confidence = min(confidence, self.pending_confidence)
            if self.pending_count >= self.profile.confirm_frames:
                if self.baseline is None:
                    self.baseline = score  # Establish context without inventing a point.
                elif score != self.baseline:
                    delta = [a - b for a, b in zip(score, self.baseline)]
                    reset = score == (self.profile.reset_score,) * 2
                    increment = (
                        sum(d > 0 for d in delta) == 1
                        and min(delta) == 0
                        and max(delta) <= self.profile.maximum_increment
                    )
                    if reset or increment:
                        events.append(
                            self._event(
                                frame,
                                "SCORE_CHANGED",
                                self.pending_pts,
                                self.pending_confidence,
                                {
                                    "previous": list(self.baseline),
                                    "current": list(score),
                                    "change_kind": "RESET" if reset else "INCREMENT",
                                },
                            )
                        )
                        self.baseline = score
        for region in self.profile.regions:
            if region.detector != "color_marker":
                continue
            observation = by_id.get(region.id, {})
            present = observation.get("accepted") and observation.get("present") is True
            state = self.markers.setdefault(
                region.id, {"count": 0, "active": False, "pts": None, "missing": 0}
            )
            if not present:
                state["missing"] += 1
                state.update(count=0, pts=None)
                if state["missing"] >= self.profile.confirm_frames:
                    state["active"] = False
            else:
                state["missing"] = 0
                if state["count"] == 0:
                    state["pts"] = frame.pts
                state["count"] += 1
                if state["count"] >= self.profile.confirm_frames and not state["active"]:
                    events.append(
                        self._event(
                            frame,
                            "VISUAL_MARKER",
                            state["pts"],
                            observation.get("confidence", 0),
                            {"region_id": region.id},
                        )
                    )
                    state["active"] = True
        return events
