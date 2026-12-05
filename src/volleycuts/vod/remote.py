"""Two-phase Twitch processing, reusing the 09.7 detector, ranking and Library."""

import asyncio
from dataclasses import asdict
from pathlib import Path
import re
import shutil
import time
from types import SimpleNamespace

from volleycuts.capture.runner import Toolchain
from volleycuts.clips.download import managed_usage
from volleycuts.clips.local_storage import inspect_destination
from volleycuts.clips.vod import render
from volleycuts.clips.winfiles import managed_directories, remove_temporary
from volleycuts.vision.activity import ActivityAnalyzer
from volleycuts.vision.detectors import VisualDetector
from volleycuts.vision.models import Frame
from volleycuts.vod.twitch_access import AccessError
from volleycuts.vod.twitch_media import (
    inspect_media,
    check_timing,
    normalize,
    SampledFrames,
    OCRCache,
)
from volleycuts.vod.twitch_process import TwitchWorker

TEMP_NAMES = ("input.ts", "input-0.ts", "input-1.ts", "normalized.mp4", "fetch.part")


def cleanup_cache(root: Path):
    if not re.fullmatch("[0-9a-f]{32}", root.name) or root.parent.name != "vod_temp":
        raise AccessError("vod_temporary_invalid")
    if not root.exists():
        return
    with managed_directories(root):
        for name in TEMP_NAMES:
            path = root / "temp" / name
            if path.exists() or path.is_symlink():
                remove_temporary(path)
    for path in (root / "temp", root / "originals", root):
        try:
            path.rmdir()
        except OSError:
            pass


def clear_window(root):
    for name in TEMP_NAMES:
        path = root / "temp" / name
        if path.exists() or path.is_symlink():
            remove_temporary(path)


async def run_remote(service, job, profile, highlights, *, worker_factory=None):
    worker = (worker_factory or TwitchWorker)()
    processor = service.processor_factory()
    cache = (service.local.data_dir / "vod_temp" / job["id"]).absolute()
    clip_id = None
    pending = None
    owned_cache = False
    try:
        tools = service.tools or Toolchain.discover()
        if cache.exists() or cache.is_symlink():
            raise AccessError("vod_temporary_exists")
        with managed_directories(cache):
            owned_cache = True
            if shutil.disk_usage(cache).free < 512 * 1024**2:
                raise AccessError("insufficient_storage")
            source = await worker.request("open", vod_id=job["vod_id"], root=str(cache))
            duration = source["duration"]
            if source["vod_id"] != job["vod_id"] or abs(duration - job["duration"]) > 2:
                raise AccessError("vod_identity_mismatch")
            job.update(
                duration=duration,
                source_fingerprint=source["fingerprint"],
                quality=source["quality"],
                phase="ANALYSIS",
                segments_total=source["segment_count"],
                segments_analyzed=0,
                received_bytes=0,
            )
            service.repo.update_job(job)
            detector, activity = VisualDetector(profile), ActivityAnalyzer(highlights, profile)
            await processor.ready()
            ocr = OCRCache(processor, profile)
            origins = {}
            signature = None
            for sequence in range(source["segment_count"]):
                if sequence and sequence % 100 == 0:
                    await worker.request("refresh")
                began = time.monotonic()
                if pending:
                    fetched = await pending
                    pending = None
                else:
                    fetched = await worker.request("fetch", index=sequence, slot=sequence % 2)
                if sequence + 1 < source["segment_count"]:
                    pending = asyncio.create_task(
                        worker.request("fetch", index=sequence + 1, slot=(sequence + 1) % 2)
                    )
                input_path = cache / "temp" / f"input-{sequence % 2}.ts"
                row = fetched["segments"][0]
                if row["index"] != sequence:
                    raise AccessError("vod_identity_mismatch")
                media, _ = await inspect_media(tools, input_path)
                check_timing(media, row["start"], row["end"])
                origin = media.video_start - row["start"]
                expected = origins.setdefault(row["group"], origin)
                if abs(origin - expected) > 0.15:
                    raise AccessError("vod_timeline_drift")
                current = (
                    media.width,
                    media.height,
                    media.video_codec,
                    media.audio_codec,
                    media.sample_rate,
                    media.channels,
                )
                if signature is not None and signature != current:
                    raise AccessError("vod_format_changed")
                signature = current
                service.repo.source_segment(job["id"], sequence, dict(**row, media=asdict(media)))
                ratio = min(1, 960 / media.width, 540 / media.height)
                width, height = (
                    max(2, int(value * ratio) // 2 * 2) for value in (media.width, media.height)
                )
                length = row["end"] - row["start"]
                bounds = source["groups"][str(row["group"])]
                async with SampledFrames(tools, input_path, width, height, length) as decoder:
                    async for index, rgb in decoder.frames():
                        pts = row["start"] + index / 3
                        if pts >= row["end"]:
                            continue
                        frame = Frame(
                            job.get("broadcaster_id", "authorized"),
                            job["vod_id"],
                            job["id"],
                            str(row["group"]),
                            sequence,
                            sequence,
                            index,
                            pts,
                            width,
                            height,
                            rgb,
                        )
                        observations = await ocr.analyze(frame)
                        service._record_frame(
                            job, frame, observations, detector, activity, duration, bounds
                        )
                remove_temporary(input_path)
                job.update(
                    analyzed_seconds=row["end"],
                    progress=row["end"] / duration * 85,
                    segments_analyzed=sequence + 1,
                    received_bytes=fetched["received_bytes"],
                    ocr_cache_hits=ocr.hits,
                    ocr_requests=ocr.misses,
                    ocr_restarts=ocr.restarts,
                    last_segment_seconds=time.monotonic() - began,
                )
                service.repo.update_job(job)
            await processor.close()
            selected = service._rank(job)
            await worker.request("refresh")
            for rank, candidate in enumerate(selected, 1):
                fetched = await worker.request(
                    "fetch", start=candidate["start"], end=candidate["end"]
                )
                rows = fetched["segments"]
                for row in rows:
                    previous = service.repo.source_segment(job["id"], row["index"])
                    if not previous or any(
                        previous[key] != row[key] for key in ("sha256", "start", "end", "group")
                    ):
                        raise AccessError("vod_segment_changed")
                media, _ = await inspect_media(tools, cache / "temp" / "input.ts")
                check_timing(media, rows[0]["start"], rows[-1]["end"])
                local_origin, _ = await normalize(
                    tools, cache / "temp" / "input.ts", cache / "temp" / "normalized.mp4", media
                )
                root = Path(job["root"])
                inspect_destination(
                    root,
                    expected_serial=job["volume_serial"],
                    limit=job["storage_limit"],
                    minimum_free=job["min_free_bytes"],
                )
                with managed_directories(root):
                    allowance = min(
                        512 * 1024**2,
                        job["storage_limit"] - managed_usage(root),
                        shutil.disk_usage(root).free - job["min_free_bytes"],
                    )
                    if allowance < 64 * 1024**2:
                        raise AccessError("insufficient_storage")
                    clip_id = service.repo.create_clip(job, candidate)
                    candidate["clip_id"] = clip_id
                    service.repo.candidate_result(job["id"], candidate)
                    seek = candidate["start"] - rows[0]["start"] + local_origin
                    validation = await render(
                        tools,
                        cache / "temp" / "normalized.mp4",
                        root / "originals" / f"{clip_id}.mp4",
                        SimpleNamespace(
                            start=seek, end=seek + candidate["end"] - candidate["start"]
                        ),
                        max_bytes=allowance,
                    )
                    service.repo.finish_clip(clip_id, validation)
                    clip_id = None
                clear_window(cache)
                job.update(
                    generated=rank,
                    progress=85 + rank / len(selected) * 15,
                    received_bytes=fetched["received_bytes"],
                )
                service.repo.update_job(job)
            job.update(
                state="SUCCEEDED",
                phase="FINISHED",
                progress=100,
                limitation="no_reliable_score_changes"
                if not job["detected"]
                else "no_candidates_above_threshold"
                if not selected
                else None,
            )
    except asyncio.CancelledError:
        job.update(state="CANCELED", error="vod_canceled")
    except Exception as error:
        from volleycuts.vod.service import SAFE_ERRORS

        category = str(error)
        job.update(
            state="FAILED",
            error=category
            if isinstance(error, AccessError) or category in SAFE_ERRORS
            else "vod_analysis_failed",
        )
    finally:
        try:
            if pending:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await worker.close()
            await processor.close()
        finally:
            if owned_cache:
                cleanup_cache(cache)
            if clip_id:
                service.repo.transition(
                    clip_id, "FAILED", expected=("RENDERING",), error_category=job.get("error")
                )
            service.repo.update_job(job)
