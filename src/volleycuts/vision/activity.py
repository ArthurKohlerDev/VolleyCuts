"""Bounded activity/relative-energy measurements, never sports event recognition."""

from collections import deque
import math
import time
from typing import Protocol

from volleycuts.vision.models import Frame, HighlightConfig, Profile, VisualEvent


class SportsDetector(Protocol):
    """Future annotated detectors must provide observed, versioned evidence."""

    def observe(self, frame: Frame) -> dict: ...


def pcm_energy(raw: bytes, start: float) -> tuple[tuple[float, float], ...]:
    import numpy as np

    if len(raw) > 192000 or len(raw) % 4 or not math.isfinite(start):
        raise ValueError("invalid audio payload")
    samples = np.frombuffer(raw, dtype="<f4")
    if not np.isfinite(samples).all():
        raise ValueError("invalid audio samples")
    return tuple(
        (start + offset / 8000, float(np.sqrt(np.mean(samples[offset : offset + 800] ** 2))))
        for offset in range(0, len(samples) - 799, 800)
    )


class ActivityAnalyzer:
    MAX_SAMPLES = 512

    def __init__(self, config: HighlightConfig, profile: Profile):
        self.config, self.profile = config, profile
        self.context = None
        self.previous = None
        self.previous_pts = None
        self.samples = deque(maxlen=self.MAX_SAMPLES)
        self.audio = deque(maxlen=900)
        self.last_audio_pts = -1.0
        self.smooth = 0.0
        self.suppressed_until = -1.0
        self.total_seconds = self.maximum_seconds = 0.0
        self.calls = self.failures = self.slow_calls = 0
        self.error = None
        self.disabled = False
        self.last_leader = 0
        self.last_score = None
        self.streak_side = self.streak = 0
        self.seen = deque(maxlen=256)

    def _reset(self, context):
        self.context = context
        self.previous = self.previous_pts = None
        self.samples.clear()
        self.audio.clear()
        self.last_audio_pts = -1.0
        self.smooth = 0.0
        self.suppressed_until = -1.0
        self.last_leader = 0
        self.last_score = None
        self.streak_side = self.streak = 0
        self.seen.clear()

    def observe(self, frame: Frame) -> None:
        started = time.perf_counter()
        try:
            if self.context != frame.context or (
                self.previous_pts is not None and frame.pts - self.previous_pts > 3
            ):
                self._reset(frame.context)
            if self.previous_pts is not None and frame.pts <= self.previous_pts:
                return
            if self.config.audio_enabled:
                for pts, energy in frame.audio:
                    # Never use audio ahead of the frame/event being evaluated.
                    if self.last_audio_pts < pts <= frame.pts:
                        self.audio.append((pts, energy))
                        self.last_audio_pts = pts
            if not self.config.visual_enabled or self.disabled:
                self.previous_pts = frame.pts
                return
            import numpy as np

            image = np.frombuffer(frame.rgb, dtype=np.uint8).reshape(frame.height, frame.width, 3)
            # At most 96 x 54 pixels, one thread, at the existing OCR frequency.
            image = image[
                :: max(1, math.ceil(frame.height / 54)), :: max(1, math.ceil(frame.width / 96))
            ]
            gray = image.astype(np.float32).mean(axis=2) / 255
            h, w = gray.shape
            yy, xx = np.mgrid[:h, :w]
            x, y = (xx + 0.5) / w, (yy + 0.5) / h
            region = self.config.playfield
            mask = (
                (x >= region.x)
                & (x < region.x + region.width)
                & (y >= region.y)
                & (y < region.y + region.height)
            )
            for excluded in [*self.profile.regions, *self.config.exclude]:
                mask &= ~(
                    (x >= excluded.x)
                    & (x < excluded.x + excluded.width)
                    & (y >= excluded.y)
                    & (y < excluded.y + excluded.height)
                )
            if int(mask.sum()) < 64:
                raise ValueError("activity region too small")
            if self.previous is not None and self.previous.shape == gray.shape:
                diff = gray[mask] - self.previous[mask]
                shift = float(np.median(diff))
                changed = float(np.mean(np.abs(diff - shift) > 0.06))
                cut = changed > 0.65 or abs(shift) > 0.25
                if cut:
                    self.suppressed_until = frame.pts + 3
                    self.smooth = 0.0
                dt = min(3.0, frame.pts - self.previous_pts)
                self.smooth += (changed - self.smooth) * (1 - math.exp(-dt / 0.7))
                self.samples.append((frame.pts, self.smooth, frame.pts < self.suppressed_until))
            self.previous, self.previous_pts = gray, frame.pts
            self.error = None
        except Exception:
            self.failures += 1
            self.error = "activity_unavailable"
            self._reset(frame.context)
            if self.failures >= 3:
                self.disabled = True
        finally:
            elapsed = time.perf_counter() - started
            self.calls += 1
            self.total_seconds += elapsed
            self.maximum_seconds = max(self.maximum_seconds, elapsed)
            self.slow_calls = self.slow_calls + 1 if elapsed > 0.05 else 0
            if self.slow_calls >= 3:
                self.disabled, self.error = True, "activity_overloaded"

    def evidence(self, event: VisualEvent) -> dict:
        pts = event.pts
        rows = [r for r in self.samples if pts - 60 <= r[0] <= pts]
        # A score animation may follow activity. Keep at most 3 s of a quiet tail.
        active = [i for i, r in enumerate(rows) if r[1] >= 0.035 and not r[2]]
        start = None
        duration = continuity = strength = 0.0
        if active and pts - rows[active[-1]][0] <= 3:
            end = active[-1]
            begin = end
            while (
                begin > 0
                and rows[begin][0] - rows[begin - 1][0] <= 3
                and rows[begin - 1][1] >= 0.025
                and not rows[begin - 1][2]
            ):
                begin -= 1
            run = rows[begin : end + 1]
            start = run[0][0]
            duration = run[-1][0] - start
            continuity = sum(r[1] >= 0.035 for r in run) / len(run)
            strength = min(1.0, sum(r[1] for r in run) / len(run) / 0.15)
        baseline = [e for t, e in self.audio if pts - 60 <= t < pts - 3]
        recent = [(t, e) for t, e in self.audio if pts - 2 <= t <= pts]
        audio = {"available": False, "relative_peak": None, "peak_seconds": 0.0}
        if len(baseline) >= 30 and recent:
            habitual = sorted(baseline)[len(baseline) // 2]
            threshold = max(0.02, habitual * 2.5)
            # Stationary loud music becomes the baseline, not a permanent bonus.
            audio = {
                "available": True,
                "relative_peak": min(20.0, max(e for _, e in recent) / max(habitual, 0.005)),
                "peak_seconds": sum(e > threshold for _, e in recent) * 0.1,
                "coverage": min(1.0, len(recent) / 20),
            }
        context = self._score_context(event)
        return {
            "version": "activity-1",
            "visual": {
                "available": bool(rows)
                and not self.disabled
                and not self.error
                and self.config.visual_enabled,
                "start_pts": start,
                "duration_seconds": duration,
                "continuity": continuity,
                "strength": strength,
                "possible_prolonged_activity": duration >= 8 and continuity >= 0.65,
                "low_activity_seconds": max(0.0, pts - rows[active[-1]][0])
                if active
                else min(60.0, pts - rows[0][0])
                if rows
                else None,
                "abrupt_motion_change": max(
                    (abs(b[1] - a[1]) for a, b in zip(rows, rows[1:]) if b[0] >= pts - 3),
                    default=0.0,
                ),
                "scene_transition": any(r[2] for r in rows if r[0] >= pts - 3),
            },
            "audio": audio,
            "score_context": context,
        }

    def _score_context(self, event: VisualEvent) -> dict:
        previous = tuple(event.evidence["previous"])
        current = tuple(event.evidence["current"])
        delta = [b - a for a, b in zip(previous, current)]
        result = {
            "tie": current[0] == current[1],
            "lead_change": False,
            "streak": 0,
            "gap_change": abs(abs(current[0] - current[1]) - abs(previous[0] - previous[1])),
        }
        if event.id in self.seen:
            return result
        self.seen.append(event.id)
        if event.confidence < 0.7 or sorted(delta) != [0, 1]:
            self.last_score = None
            self.last_leader = self.streak = self.streak_side = 0
            return result
        if self.last_score != previous:
            self.last_leader = (previous[0] > previous[1]) - (previous[0] < previous[1])
            self.streak = 0
        leader = (current[0] > current[1]) - (current[0] < current[1])
        result["lead_change"] = bool(leader and self.last_leader and leader != self.last_leader)
        if leader:
            self.last_leader = leader
        side = delta.index(1) + 1
        self.streak = min(99, self.streak + 1) if self.streak_side == side else 1
        self.streak_side, self.last_score = side, current
        result["streak"] = self.streak
        return result

    def status(self) -> dict:
        return {
            "visual_enabled": self.config.visual_enabled,
            "audio_enabled": self.config.audio_enabled,
            "error": self.error,
            "disabled": self.disabled,
            "frames": self.calls,
            "analysis_seconds": self.total_seconds,
            "maximum_seconds": self.maximum_seconds,
            "history_samples": len(self.samples),
            "audio_samples": len(self.audio),
        }
