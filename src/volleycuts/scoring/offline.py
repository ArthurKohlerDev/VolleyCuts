"""Explicit offline experiment: H06.4 export -> score -> selection -> validated MP4s."""

import argparse
import asyncio
import csv
import hashlib
import html
import json
from dataclasses import asdict
from pathlib import Path

from volleycuts.capture.runner import Toolchain
from volleycuts.clips.vod import VodError, probe, render
from volleycuts.scoring.engine import (
    ScoreSignal,
    Weights,
    build_candidates,
    classification,
    select_candidates,
)

DETECTOR_COMMIT = "4b1e5529451533724c3a26e1bed07bb75bbca124"
DEFAULT_INTERVALS = ((5280.0, 5580.0), (8880.0, 9180.0))


def load_h064(path: Path, intervals: list[tuple[float, float]]) -> list[ScoreSignal]:
    """Lossy historical export: never manufacture confidence or stable observations."""
    signals = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            pts, confirmed = float(row["primeira_leitura_s"]), float(row["confirmacao_s"])
            if not any(start <= pts < end for start, end in intervals):
                continue
            if not 0.665 <= confirmed - pts <= 1:
                raise ValueError("H06.4 3-FPS confirmation evidence invalid")
            previous, current = json.loads(row["anterior"]), json.loads(row["atual"])
            if row["tipo"] not in {"INCREMENT", "RESET"}:
                raise ValueError("unsupported change kind")
            seed = (row["trecho"], pts, previous, current)
            identifier = hashlib.sha256(repr(seed).encode()).hexdigest()[:32]
            signals.append(
                ScoreSignal(
                    identifier,
                    ("h064-export", row["trecho"]),
                    pts,
                    tuple(previous),
                    tuple(current),
                    True,
                    warning=bool(row.get("alerta_revisao")),
                )
            )
    return signals


def outside_git(path: Path) -> bool:
    return all(not (p / ".git").exists() for p in (path, *path.parents))


def vod_time(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, millis = divmod(millis, 3600000)
    minutes, millis = divmod(millis, 60000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def write_indexes(output: Path, report: dict) -> None:
    for row in report["clips"]:
        row["start_time"] = vod_time(row["start"])
        row["end_time"] = vod_time(row["end"])
        row["event_times"] = "; ".join(vod_time(s["pts"]) for s in row["events"])
    (output / "index.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    columns = [
        "rank",
        "filename",
        "start",
        "end",
        "start_time",
        "end_time",
        "event_times",
        "duration",
        "previous",
        "current",
        "score",
        "classification",
        "experimental",
        "reasons",
        "state",
    ]
    with (output / "index.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in report["clips"]:
            writer.writerow({**row, "reasons": "; ".join(row["reasons"])})
    cards = []
    for row in report["clips"]:

        def e(v):
            return html.escape(str(v), quote=True)

        video = (
            f'<video controls preload="none" src="{e(row["filename"])}"></video>'
            if row["state"] == "SUCCEEDED"
            else ""
        )
        cards.append(
            f"<article><h2>#{row['rank']} · {row['score']}/100 · "
            f"{e(row['classification'])} · EXPERIMENTAL</h2>"
            f"<p>{e(row['filename'])} · VOD {e(row['start_time'])}–"
            f"{e(row['end_time'])} · {e(row['previous'])} → {e(row['current'])}</p>"
            f"{video}<p>{e('; '.join(row['reasons']))}</p>"
            f"<p>Renderização: {e(row['state'])}</p></article>"
        )
    (output / "biblioteca.html").write_text(
        '<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; media-src 'self'; connect-src 'none'\">"
        "<title>VolleyCuts 08.1 — biblioteca experimental</title><style>"
        "body{font:17px system-ui;background:#131a20;color:#eee;max-width:1000px;"
        "margin:30px auto;padding:20px}article{border-top:1px solid #657;padding:20px 0}"
        "video{width:100%}p{overflow-wrap:anywhere}</style><h1>Clipes experimentais</h1>"
        "<p>Ordenados por confiabilidade do evento visual. Qualidade esportiva e OCR "
        "aguardam revisão humana. Não são categorias de ataque, ponto ou vitória.</p>"
        + "".join(cards)
        + "</html>",
        encoding="utf-8",
    )


async def execute(args) -> dict:
    source = args.media.absolute()
    if not source.is_file() or source.suffix.lower() != ".mp4":
        raise ValueError("local MP4 required")
    if any(p.is_symlink() for p in (source, *source.parents)):
        raise ValueError("linked media path rejected")
    output = args.output.resolve()
    if not outside_git(output) or output.exists():
        raise ValueError("output must be a new directory outside Git")
    tools = Toolchain("", args.tools / "ffmpeg.exe", args.tools / "ffprobe.exe")
    metadata = await probe(tools, source)
    intervals = args.interval or DEFAULT_INTERVALS
    if any(not 0 <= start < end <= metadata["duration"] for start, end in intervals):
        raise ValueError("interval outside media")
    signals = load_h064(args.events, intervals)
    candidates, duplicates = build_candidates(signals, metadata["duration"])
    selected = select_candidates(candidates, limit=args.limit, experimental=args.experimental_top)
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "mission": "08.1",
        "experimental": True,
        "human_validated": False,
        "detector_commit": DETECTOR_COMMIT,
        "timing": "H06.4 approximate VOD seconds",
        "event_export_sha256": hashlib.sha256(args.events.read_bytes()).hexdigest(),
        "intervals": intervals,
        "signals": len(signals),
        "duplicate_events": duplicates,
        "candidate_groups": len(candidates),
        "selected": len(selected),
        "weights": asdict(Weights()),
        "production_threshold": 60,
        "source_stat": {"size": source.stat().st_size, "mtime_ns": source.stat().st_mtime_ns},
        "unavailable_signals": ["OCR confidence", "stability before/after"],
        "candidates": [asdict(c) for c in sorted(candidates, key=lambda c: -c.score)],
        "clips": [],
    }
    write_indexes(output, report)
    for rank, c in enumerate(selected, 1):
        row = {
            "rank": rank,
            "filename": f"{rank:02d}-score-{c.score}-{c.id}.mp4",
            "start": c.start,
            "end": c.end,
            "duration": c.end - c.start,
            "previous": c.signals[0].previous,
            "current": c.signals[-1].current,
            "score": c.score,
            "classification": classification(c.score),
            "experimental": True,
            "reasons": c.reasons,
            "state": "RENDERING",
            "events": [asdict(s) for s in c.signals],
        }
        report["clips"].append(row)
        write_indexes(output, report)
        try:
            row["validation"] = await render(tools, source, output / row["filename"], c)
            row["state"] = "SUCCEEDED"
        except Exception as error:
            row["state"] = "FAILED"
            row["error"] = str(error) if isinstance(error, VodError) else "offline_render_failed"
        write_indexes(output, report)
        print(f"{rank}/{len(selected)} score={c.score} {row['state']}", flush=True)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=10, choices=range(1, 11))
    parser.add_argument("--experimental-top", action="store_true")
    parser.add_argument("--interval", type=float, nargs=2, action="append")
    args = parser.parse_args()
    try:
        report = asyncio.run(execute(args))
    except Exception:
        parser.exit(1, "offline_experiment_failed: verify local inputs and tools\n")
    if not report["clips"] or any(r["state"] != "SUCCEEDED" for r in report["clips"]):
        parser.exit(1, "experiment_empty_or_incomplete: inspect local index.json\n")


if __name__ == "__main__":
    main()
