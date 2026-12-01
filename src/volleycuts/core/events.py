"""Events exposed internally for future capture integration."""

from dataclasses import dataclass


@dataclass(frozen=True)
class StreamStarted:
    stream_id: str
    broadcaster_id: str


@dataclass(frozen=True)
class StreamMonitoringActivated:
    """A confirmed live is available to consumers for this monitoring activation.

    ``(broadcaster_id, stream_id)`` identifies the live across restarts;
    ``activation_id`` identifies this delivery epoch. Consumers should make their
    activation operation idempotent and must not interpret this as a new Twitch live.
    """

    stream_id: str
    broadcaster_id: str
    activation_id: str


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
