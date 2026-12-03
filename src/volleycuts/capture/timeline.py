"""Epoch-scoped media timestamps and reservations for capture consumers.

This module only tracks metadata. It does not open or delete media files.
"""

import math
from dataclasses import dataclass
from threading import RLock
from typing import Callable
from uuid import uuid4


class TimelineError(ValueError):
    """A requested interval cannot be established safely."""


@dataclass(frozen=True, slots=True)
class Segment:
    stream_id: str
    broadcaster_id: str
    epoch: str
    sequence: int
    start_pts: float
    end_pts: float
    relative_path: str
    size: int
    codec_signature: str
    timeline_group: str | None = None

    def __post_init__(self):
        if (
            not self.stream_id
            or not self.broadcaster_id
            or not self.epoch
            or not self.codec_signature
            or self.sequence < 0
            or not math.isfinite(self.start_pts)
            or not math.isfinite(self.end_pts)
            or self.end_pts <= self.start_pts
            or self.size <= 0
            or not self.relative_path
        ):
            raise TimelineError("invalid segment metadata")


@dataclass(frozen=True, slots=True)
class Lease:
    token: str
    segments: tuple[Segment, ...]


class Timeline:
    """Bounded index; callers serialize file operations with the returned lease."""

    def __init__(self, *, gap_tolerance: float = 0.1):
        if not math.isfinite(gap_tolerance) or not 0 <= gap_tolerance <= 1:
            raise TimelineError("invalid gap tolerance")
        self.gap_tolerance = gap_tolerance
        self._segments: list[Segment] = []
        self._reservations: dict[tuple[str, int], int] = {}
        self._epochs: set[str] = set()
        self._last: Segment | None = None
        self._leases: dict[str, Lease] = {}
        self._lock = RLock()

    def append(self, segment: Segment) -> None:
        with self._lock:
            if self._last:
                previous = self._last
                if segment.epoch == previous.epoch:
                    if (
                        segment.stream_id != previous.stream_id
                        or segment.broadcaster_id != previous.broadcaster_id
                    ):
                        raise TimelineError("discontinuous epoch")
                    same_group = segment.timeline_group == previous.timeline_group
                    if same_group and (
                        segment.sequence <= previous.sequence
                        or segment.start_pts < previous.start_pts
                    ):
                        raise TimelineError("discontinuous epoch")
                elif segment.epoch in self._epochs:
                    raise TimelineError("epoch cannot be reused")
            self._epochs.add(segment.epoch)
            self._segments.append(segment)
            self._last = segment

    def reserve(self, epoch: str, start: float, end: float) -> Lease:
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            raise TimelineError("invalid window")
        with self._lock:
            selected = tuple(
                item
                for item in self._segments
                if item.epoch == epoch and item.end_pts > start and item.start_pts < end
            )
            if selected and selected[0].start_pts > start:
                predecessor = next(
                    (
                        item
                        for item in reversed(self._segments)
                        if item.epoch == epoch
                        and item.sequence == selected[0].sequence - 1
                        and item.start_pts <= start
                        and item.end_pts <= start
                    ),
                    None,
                )
                if predecessor:
                    selected = (predecessor, *selected)
            if not selected or selected[0].start_pts > start or selected[-1].end_pts < end:
                raise TimelineError("window unavailable")
            for previous, current in zip(selected, selected[1:]):
                if (
                    current.sequence != previous.sequence + 1
                    or abs(current.start_pts - previous.end_pts) > self.gap_tolerance
                    or current.codec_signature != previous.codec_signature
                    or current.timeline_group != previous.timeline_group
                ):
                    raise TimelineError("window crosses discontinuity")
            for item in selected:
                key = (item.epoch, item.sequence)
                self._reservations[key] = self._reservations.get(key, 0) + 1
            lease = Lease(uuid4().hex, selected)
            self._leases[lease.token] = lease
            return lease

    def release(self, lease: Lease) -> None:
        with self._lock:
            if not isinstance(lease, Lease) or self._leases.get(lease.token) is not lease:
                raise TimelineError("invalid lease")
            keys = [(item.epoch, item.sequence) for item in lease.segments]
            del self._leases[lease.token]
            for key in keys:
                self._reservations[key] -= 1
                if not self._reservations[key]:
                    del self._reservations[key]

    def evict_oldest(self) -> Segment:
        """Remove oldest metadata only if unreserved; caller owns file deletion."""
        with self._lock:
            if not self._segments:
                raise TimelineError("empty buffer")
            item = self._segments[0]
            if self._reservations.get((item.epoch, item.sequence)):
                raise TimelineError("oldest segment reserved")
            return self._segments.pop(0)

    def evict(self, segment: Segment) -> None:
        """Remove one indexed segment after its managed file is safely removed."""
        with self._lock:
            key = (segment.epoch, segment.sequence)
            if self._reservations.get(key):
                raise TimelineError("segment reserved")
            try:
                self._segments.remove(segment)
            except ValueError:
                return

    def enforce_limits(
        self, *, max_seconds: float, max_bytes: int, remove: Callable[[Segment], None]
    ) -> tuple[Segment, ...]:
        """Evict in order while holding the reservation lock; stop on failure.

        The callback must safely delete the corresponding managed file, or raise.
        Metadata is removed only after the callback succeeds.
        """
        if not math.isfinite(max_seconds) or max_seconds <= 0 or max_bytes <= 0:
            raise TimelineError("invalid buffer limits")
        removed = []
        with self._lock:
            total_bytes = sum(item.size for item in self._segments)
            total_seconds = sum(item.end_pts - item.start_pts for item in self._segments)
            while self._segments and (total_bytes > max_bytes or total_seconds > max_seconds):
                item = self._segments[0]
                if self._reservations.get((item.epoch, item.sequence)):
                    raise TimelineError("buffer limit blocked by reservation")
                remove(item)
                self._segments.pop(0)
                total_bytes -= item.size
                total_seconds -= item.end_pts - item.start_pts
                removed.append(item)
        return tuple(removed)

    def snapshot(self) -> tuple[Segment, ...]:
        with self._lock:
            return tuple(self._segments)
