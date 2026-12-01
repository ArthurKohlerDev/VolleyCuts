"""Validated descriptions of supported capture sources.

Descriptions are not themselves process launchers and do not contain credentials.
"""

from dataclasses import dataclass

from volleycuts.twitch.monitor import MonitorError, channel_login


@dataclass(frozen=True, slots=True)
class TwitchSource:
    broadcaster_id: str
    stream_id: str
    login: str

    def __post_init__(self):
        if not self.broadcaster_id.isdecimal() or not self.stream_id.isdecimal():
            raise ValueError("invalid Twitch identity")
        try:
            canonical = channel_login(self.login)
        except MonitorError:
            raise ValueError("invalid canonical login") from None
        if canonical != self.login:
            raise ValueError("invalid canonical login")

    def streamlink_arguments(self, quality: str) -> tuple[str, ...]:
        if quality not in {"720p60", "720p", "480p", "best", "worst"}:
            raise ValueError("invalid quality")
        return ("--stdout", f"https://www.twitch.tv/{self.login}", quality)

    @property
    def streamlink_url(self) -> str:
        return f"https://www.twitch.tv/{self.login}"

    def streamlink_quality(self, quality: str) -> str:
        fallbacks = {
            "720p60": "720p60,720p,480p,best",
            "720p": "720p,480p,best",
            "480p": "480p,best",
        }
        if quality not in fallbacks:
            raise ValueError("invalid quality")
        return fallbacks[quality]


@dataclass(frozen=True, slots=True)
class SyntheticSource:
    """Fixed local test patterns; no browser-supplied input or filter expressions."""

    width: int = 1280
    height: int = 720
    fps: int = 30
    marker_change_pts: float | None = None

    def __post_init__(self):
        if (self.width, self.height, self.fps) not in {(1280, 720, 30), (640, 360, 30)}:
            raise ValueError("invalid synthetic format")

    def ffmpeg_inputs(self) -> tuple[str, ...]:
        video = f"testsrc2=size={self.width}x{self.height}:rate={self.fps}"
        audio = "sine=frequency=1000:sample_rate=48000"
        if self.marker_change_pts is not None:
            marker = f"{self.marker_change_pts:.3f}"
            video += (
                ",drawbox=x=0:y=0:w=48:h=48:color=red:t=fill:enable='lt(t,"
                + marker
                + ")',drawbox=x=0:y=0:w=48:h=48:color=blue:t=fill:enable='gte(t,"
                + marker
                + ")'"
            )
            audio = f"aevalsrc=if(gte(t\\,{marker})\\,0.1*sin(2*PI*1000*t)\\,0):s=48000"
        return (
            "-re",
            "-f",
            "lavfi",
            "-i",
            video,
            "-re",
            "-f",
            "lavfi",
            "-i",
            audio,
        )
