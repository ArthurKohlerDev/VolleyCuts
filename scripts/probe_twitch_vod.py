"""Explicit, isolated public-VOD access proof. Never reads app credentials or databases."""

import argparse
import asyncio
from dataclasses import asdict
import hashlib
import json
import logging
import traceback
import tempfile
from pathlib import Path
from types import SimpleNamespace

from volleycuts.vod.source import AnalysisError, video_id
from volleycuts.vod.twitch_access import TwitchAccess
from volleycuts.capture.probe import _parse_probe
from volleycuts.capture.runner import Toolchain
from volleycuts.clips.vod import render, run_tool, probe, VodError


async def inspect_media(tools, source):
    data = await run_tool(
        [
            str(tools.ffprobe),
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_packets",
            "-show_streams",
            "-show_format",
            "-show_entries",
            "stream=index,codec_type,codec_name,width,height,sample_rate,channels:packet=stream_index,pts_time,duration_time:format=start_time",
            "-of",
            "json",
            str(source),
        ],
        timeout=20,
        capture=True,
        maximum=4 * 1024**2,
    )
    info = _parse_probe(data, source.stat().st_size)
    return info, float(json.loads(data)["format"]["start_time"])


def download_window(access, archive, start, end, source):
    rows = archive.window(start, end)
    hashes = []
    total = 0
    with source.open("xb") as stream:
        for row in rows:
            payload = access.fetch(row)
            total += len(payload)
            if total > 128 * 1024**2:
                raise AnalysisError("vod_temporary_limit")
            stream.write(payload)
            hashes.append(hashlib.sha256(payload).hexdigest())
    return rows, hashes


async def temporal_proof(access, archive, report, parent, tools):
    targets = [2.0, archive.duration / 2 + 1.25, archive.duration - 9.25]
    report["phase"] = "temporal_retrieval"
    report["windows"] = []
    origins = []
    cache = Path(tempfile.mkdtemp(prefix="owned-vod-proof-", dir=parent)).resolve()
    if not cache.is_relative_to(parent.resolve()):
        raise AnalysisError("vod_temporary_invalid")
    try:
        first = []
        for index, start in enumerate(targets):
            source = cache / f"{index}.ts"
            rows, hashes = download_window(access, archive, start, start + 5, source)
            info, format_start = await inspect_media(tools, source)
            span = rows[-1].end - rows[0].start
            if (
                abs(info.video_end - info.video_start - span) > 0.35
                or abs(info.video_start - info.audio_start) > 0.2
                or abs(info.video_end - info.audio_end) > 0.25
            ):
                raise AnalysisError("vod_timeline_invalid")
            origin = info.video_start - rows[0].start
            origins.append(origin)
            first.append(hashes)
            report["windows"].append(
                dict(
                    start=start,
                    end=start + 5,
                    first_segment=rows[0].index,
                    segments=len(rows),
                    media=asdict(info),
                    pts_origin=origin,
                )
            )
            source.unlink()
        if max(origins) - min(origins) > 0.15:
            raise AnalysisError("vod_timeline_drift")
        fresh = access.discover()
        if fresh.fingerprint != archive.fingerprint:
            raise AnalysisError("vod_identity_changed")
        for index, start in enumerate(targets):
            source = cache / f"{index}.ts"
            rows, hashes = download_window(access, fresh, start, start + 5, source)
            if hashes != first[index]:
                raise AnalysisError("vod_segment_changed")
            info, format_start = await inspect_media(tools, source)
            normalized = cache / f"normalized-{index}.mp4"
            await run_tool(
                [
                    str(tools.ffmpeg),
                    "-v",
                    "error",
                    "-xerror",
                    "-nostdin",
                    "-n",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(source),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0",
                    "-c",
                    "copy",
                    "-avoid_negative_ts",
                    "make_zero",
                    "-movflags",
                    "+faststart",
                    "-fs",
                    str(128 * 1024**2),
                    str(normalized),
                ],
                timeout=40,
            )
            normal_info, _ = await inspect_media(tools, normalized)
            if (
                abs(
                    (info.video_start - normal_info.video_start)
                    - (info.audio_start - normal_info.audio_start)
                )
                > 0.025
            ):
                raise AnalysisError("vod_normalization_timing")
            normal = await probe(tools, normalized)
            seek = start - rows[0].start + float(normal["video"].get("start_time", 0))
            output = parent / f"{report['proof_id']}-{index}.mp4"
            validation = await render(
                tools, normalized, output, SimpleNamespace(start=seek, end=seek + 5)
            )
            png = parent / f"{report['proof_id']}-{index}.png"
            await run_tool(
                [
                    str(tools.ffmpeg),
                    "-v",
                    "error",
                    "-nostdin",
                    "-n",
                    "-ss",
                    str(seek),
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(normalized),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=960:-2",
                    str(png),
                ]
            )
            report["windows"][index].update(
                retrieval_hashes_match=True,
                validation=validation,
                output=output.name,
                preview=png.name,
                seek=seek,
            )
            source.unlink()
            normalized.unlink()
        report["pts_origin_spread"] = max(origins) - min(origins)
    finally:
        for path in cache.iterdir():
            if (
                path.parent == cache
                and path.is_file()
                and not path.is_symlink()
                and path.suffix in (".ts", ".mp4")
            ):
                path.unlink()
        cache.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--consent", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--tools", type=Path)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    report = {"mission": "09.7.1", "phase": "discovery", "success": False}
    report["proof_id"] = args.report.stem
    access = None
    try:
        if not args.consent:
            raise AnalysisError("authorization_required")
        identifier = video_id(args.url)
        report["vod_id"] = identifier
        access = TwitchAccess(identifier)
        archive = access.discover()
        report.update(
            duration=archive.duration,
            quality=archive.quality,
            segments=len(archive.segments),
            discontinuities=len({s.group for s in archive.segments}) - 1,
            fingerprint=archive.fingerprint,
        )
        if args.tools:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            asyncio.run(
                temporal_proof(
                    access,
                    archive,
                    report,
                    args.report.parent.resolve(),
                    Toolchain("", args.tools / "ffmpeg.exe", args.tools / "ffprobe.exe"),
                )
            )
        report["success"] = True
    except (AnalysisError, VodError) as error:
        report["error"] = str(error)
    except Exception as error:
        report.update(
            error="vod_proof_failed",
            error_type=type(error).__name__,
            error_location=[
                f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                for frame in traceback.extract_tb(error.__traceback__)
            ],
        )
    finally:
        if access:
            report.update(requests=access.policy.requests, received_bytes=access.policy.bytes)
            access.close()
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2)
        print(json.dumps(report), flush=True)
    raise SystemExit(0 if report["success"] else 1)


if __name__ == "__main__":
    main()
