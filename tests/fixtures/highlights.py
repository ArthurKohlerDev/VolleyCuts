"""Synthetic activity and score changes; these are not annotated sports rallies."""

from dataclasses import dataclass
from pathlib import Path

from tests.fixtures.vision import ScoreboardSource, scoreboard


@dataclass(frozen=True, slots=True)
class ActivitySource(ScoreboardSource):
    def ffmpeg_inputs(self):
        return (
            *ScoreboardSource.ffmpeg_inputs(self),
            "-af",
            "volume=if(between(t\\,49\\,50)+between(t\\,14\\,14.4)\\,4\\,0.3):eval=frame",
        )


def make_source(directory: Path, seconds=68):
    import cv2

    directory.mkdir()
    lines = []
    for index in range(seconds * 3):
        second = (index / 3) % 60
        a = (
            0
            if second < 6 or second >= 58
            else 1
            if second < 18
            else 2
            if second < 32
            else 3
            if second < 50
            else 4
        )
        image = scoreboard(a, 0)
        if 34 <= second < 50:
            x = 80 + (index * 170) % 400
            image[160:280, x : x + 100] = 255
        if 52 <= second < 56:
            image[110:] = 255 if index % 2 else 0
        filename = f"activity-{index:04d}.png"
        assert cv2.imwrite(str(directory / filename), cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
        lines.extend((f"file '{filename}'", "duration 0.333333333"))
    lines.append(f"file '{filename}'")
    manifest = directory / "source.txt"
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ActivitySource(640, 360, 30, manifest=manifest)
