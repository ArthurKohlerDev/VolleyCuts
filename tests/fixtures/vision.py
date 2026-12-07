"""Deterministic scoreboard images and a real-time synthetic FFmpeg source."""

from dataclasses import dataclass
from pathlib import Path

from volleycuts.capture.sources import SyntheticSource


def scoreboard(
    a=10, b=8, *, width=640, height=360, contrast=255, menu=False, occluded=False, marker=False
):
    import cv2
    import numpy as np

    image = np.zeros((360, 640, 3), dtype=np.uint8)
    if menu:
        cv2.putText(
            image, "MENU", (55, 76), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (contrast,) * 3, 3, cv2.LINE_AA
        )
    else:
        for text, x in ((str(a), 54), (str(b), 214)):
            cv2.putText(
                image, text, (x, 76), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (contrast,) * 3, 3, cv2.LINE_AA
            )
    if occluded:
        cv2.rectangle(image, (45, 25), (85, 90), (0, 0, 0), -1)
    if marker:
        cv2.rectangle(image, (480, 28), (544, 83), (255, 0, 0), -1)
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_LINEAR)


@dataclass(frozen=True, slots=True)
class ScoreboardSource(SyntheticSource):
    manifest: Path = Path(".")

    def ffmpeg_inputs(self):
        return (
            "-re",
            "-f",
            "concat",
            "-safe",
            "1",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(self.manifest),
            "-re",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:sample_rate=48000",
            "-vf",
            "fps=30",
        )


def make_source(directory: Path, seconds=42):
    import cv2

    directory.mkdir()
    lines = []
    for second in range(seconds):
        if second < 6:
            a, b = 10, 8
        elif second < 12:
            a, b = 11, 8
        elif second < 18:
            a, b = 0, 0
        elif second < 34:
            a, b = 1, 0
        else:
            a, b = 2, 0
        image = scoreboard(
            a,
            b,
            contrast=160 if second == 5 else 255,
            menu=24 <= second < 28,
            occluded=second == 10,
            marker=8 <= second < 10,
        )
        filename = f"score-{second:03d}.png"
        assert cv2.imwrite(str(directory / filename), cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
        lines.extend((f"file '{filename}'", "duration 1"))
    lines.append(f"file 'score-{seconds - 1:03d}.png'")
    manifest = directory / "source.txt"
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ScoreboardSource(640, 360, 30, manifest=manifest)
