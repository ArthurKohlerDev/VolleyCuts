"""Events exposed internally for future capture integration."""

from dataclasses import dataclass


@dataclass(frozen=True)
class StreamStarted:
    stream_id: str
    broadcaster_id: str


@dataclass(frozen=True)
class StreamEnded:
    stream_id: str
    broadcaster_id: str


@dataclass(frozen=True)
class MonitoringStarted:
    broadcaster_id: str


@dataclass(frozen=True)
class MonitoringStopped:
    broadcaster_id: str


@dataclass(frozen=True)
class MonitoringInterrupted:
    broadcaster_id: str
    reason: str


@dataclass(frozen=True)
class MonitoringRecovered:
    broadcaster_id: str
