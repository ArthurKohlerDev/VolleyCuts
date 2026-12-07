"""Validated profiles and media-time contracts, without native dependencies."""

from dataclasses import dataclass, field
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class VisionError(Exception):
    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Preprocess(InputModel):
    grayscale: bool = True
    contrast: float = Field(default=1, ge=0.5, le=3)
    scale: float = Field(default=2, ge=1, le=4)
    threshold: Literal["none", "otsu", "binary", "adaptive"] = "otsu"
    threshold_value: int = Field(default=127, ge=0, le=255)
    denoise: bool = False
    invert: bool = False
    hsv_lower: tuple[int, int, int] | None = None
    hsv_upper: tuple[int, int, int] | None = None

    @model_validator(mode="after")
    def valid_mask(self):
        if (self.hsv_lower is None) != (self.hsv_upper is None):
            raise ValueError("both color bounds are required")
        if self.hsv_lower is not None:
            for i, maximum in enumerate((179, 255, 255)):
                if not 0 <= self.hsv_lower[i] <= self.hsv_upper[i] <= maximum:
                    raise ValueError("invalid color bounds")
        return self


class Region(InputModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    name: str = Field(min_length=1, max_length=80)
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)
    detector: Literal["numeric", "color_marker"] = "numeric"
    role: Literal["score_a", "score_b", "set", "indicator"] = "indicator"
    preprocess: Preprocess = Field(default_factory=Preprocess)
    minimum: int = Field(default=0, ge=0, le=999)
    maximum: int = Field(default=99, ge=0, le=999)
    marker_fraction: float = Field(default=0.5, gt=0, le=1)

    @model_validator(mode="after")
    def bounded(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("region exceeds image")
        if self.minimum > self.maximum:
            raise ValueError("invalid numeric bounds")
        if self.detector == "color_marker" and self.preprocess.hsv_lower is None:
            raise ValueError("color markers require an explicit color mask")
        return self


class Profile(InputModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    name: str = Field(min_length=1, max_length=80)
    calibration: Literal["UNCALIBRATED", "SYNTHETIC", "USER_CONFIGURED"] = "UNCALIBRATED"
    regions: list[Region] = Field(default_factory=list, max_length=4)
    confirm_frames: int = Field(default=3, ge=2, le=10)
    minimum_confidence: float = Field(default=0.7, ge=0.5, le=1)
    maximum_increment: int = Field(default=1, ge=1, le=5)
    reset_score: int = Field(default=0, ge=0, le=99)

    @model_validator(mode="after")
    def unique_regions(self):
        if len({r.id for r in self.regions}) != len(self.regions):
            raise ValueError("duplicate region id")
        roles = [r.role for r in self.regions if r.role in {"score_a", "score_b"}]
        if len(set(roles)) != len(roles):
            raise ValueError("duplicate score role")
        return self


class ActivityRegion(InputModel):
    x: float = Field(default=0, ge=0, lt=1)
    y: float = Field(default=0.25, ge=0, lt=1)
    width: float = Field(default=1, gt=0, le=1)
    height: float = Field(default=0.75, gt=0, le=1)

    @model_validator(mode="after")
    def bounded(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("activity region exceeds image")
        return self


class HighlightConfig(InputModel):
    visual_enabled: bool = True
    audio_enabled: bool = False
    playfield: ActivityRegion = Field(default_factory=ActivityRegion)
    exclude: list[ActivityRegion] = Field(default_factory=list, max_length=8)


class VisionConfig(InputModel):
    enabled: bool = False
    profile_id: str = Field(default="just-volleyball", pattern=r"^[a-z][a-z0-9-]{0,47}$")
    fps: float = Field(default=3, ge=0.5, le=6)
    frame_queue_size: int = Field(default=6, ge=1, le=12)
    highlights: HighlightConfig = Field(default_factory=HighlightConfig)


@dataclass(frozen=True, slots=True)
class Frame:
    broadcaster_id: str
    stream_id: str
    epoch: str
    timeline_group: str
    segment_id: int
    sequence: int
    index: int
    pts: float
    width: int
    height: int
    rgb: bytes
    queued_at: float = field(default_factory=time.monotonic)
    audio: tuple[tuple[float, float], ...] = ()
    audio_error: str | None = None

    @property
    def context(self):
        return self.broadcaster_id, self.stream_id, self.epoch, self.timeline_group

    @property
    def key(self):
        return self.segment_id, self.index


class VisualEvent(InputModel):
    id: str
    type: Literal[
        "SCORE_CHANGED",
        "POINT_SCORED",
        "RALLY_STARTED",
        "RALLY_ENDED",
        "SET_WON",
        "MATCH_WON",
        "VISUAL_MARKER",
    ]
    broadcaster_id: str
    stream_id: str
    epoch: str
    timeline_group: str
    pts: float
    confidence: float = Field(ge=0, le=1)
    source: str
    detector_version: str
    evidence: dict


def initial_profiles() -> list[Profile]:
    return [
        Profile(id="just-volleyball", name="Just Volleyball — aguardando calibração"),
        Profile(
            id="synthetic-scoreboard",
            name="Placar sintético de teste",
            calibration="SYNTHETIC",
            regions=[
                Region(
                    id="team-a",
                    name="Equipe A sintética",
                    x=0.075,
                    y=0.075,
                    width=0.145,
                    height=0.17,
                    role="score_a",
                    preprocess=Preprocess(invert=True),
                ),
                Region(
                    id="team-b",
                    name="Equipe B sintética",
                    x=0.325,
                    y=0.075,
                    width=0.145,
                    height=0.17,
                    role="score_b",
                    preprocess=Preprocess(invert=True),
                ),
                Region(
                    id="marker",
                    name="Indicador vermelho sintético",
                    x=0.75,
                    y=0.08,
                    width=0.1,
                    height=0.15,
                    detector="color_marker",
                    preprocess=Preprocess(hsv_lower=(0, 150, 100), hsv_upper=(10, 255, 255)),
                ),
            ],
        ),
    ]
