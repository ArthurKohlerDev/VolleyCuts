"""Loopback controls for the managed capture service."""

import asyncio
import re
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from volleycuts.capture.dependencies import diagnostics
from volleycuts.capture.rendering import RenderError
from volleycuts.capture.service import CaptureServiceError


class CaptureConfigInput(BaseModel):
    enabled: bool = False
    consent: bool = False
    auto_start: bool = False
    quality: str = "720p60"
    buffer_seconds: int = Field(default=180, ge=15, le=1800)
    max_bytes: int = Field(default=536870912, ge=8 * 1024**2, le=8 * 1024**3)
    min_free_bytes: int = Field(default=1073741824, ge=0, le=64 * 1024**3)
    directory: str = Field(default="", max_length=1000)


class LocalClipInput(BaseModel):
    request_key: str = Field(min_length=1, max_length=128)
    mode: Literal["LAST_SECONDS", "EVENT"] = "LAST_SECONDS"
    duration: float = Field(default=30, ge=5, le=60)
    broadcaster_id: str | None = Field(default=None, max_length=128)
    stream_id: str | None = Field(default=None, max_length=128)
    epoch: str | None = Field(default=None, max_length=32)
    timeline_group: str | None = Field(default=None, max_length=128)
    event_pts: float | None = None
    before_seconds: float | None = Field(default=None, ge=0, le=60)
    after_seconds: float | None = Field(default=None, ge=0, le=60)


def public_job(job: dict | None) -> dict | None:
    if job is None:
        return None
    visible = {
        "id",
        "mode",
        "state",
        "created_at",
        "updated_at",
        "start_pts",
        "end_pts",
        "event_pts",
        "error_category",
        "cancel_requested",
        "segment_count",
        "actual_start",
        "actual_end",
        "render_seconds",
    }
    return {key: value for key, value in job.items() if key in visible}


def capture_router(service, local_clips=None):
    router = APIRouter()

    @router.get("/api/v1/capture/dependencies")
    async def dependencies():
        return {"dependencies": await asyncio.to_thread(diagnostics)}

    @router.get("/api/v1/capture/config")
    async def config():
        return {"config": await asyncio.to_thread(service.config)}

    @router.put("/api/v1/capture/config")
    async def update_config(body: CaptureConfigInput):
        try:
            config = service.update_config(body.model_dump())
            if service.capture_task and not service.capture_task.done():
                await service.stop(manual=False)
            return {"config": config}
        except CaptureServiceError as exc:
            return JSONResponse(status_code=400, content={"detail": exc.category})

    @router.get("/api/v1/capture/status")
    async def status():
        try:
            return await asyncio.to_thread(service.status)
        except CaptureServiceError as exc:
            return JSONResponse(status_code=503, content={"detail": exc.category})

    @router.get("/api/v1/capture/buffer")
    async def buffer():
        try:
            value = await asyncio.to_thread(service.status)
            return {
                "duration_seconds": value["buffer_seconds"],
                "continuous_seconds": value["continuous_seconds"],
                "bytes": value["buffer_bytes"],
                "managed_bytes": value["managed_bytes"],
                "validation_pending_bytes": value["validation_pending_bytes"],
                "segments": value["segments"],
                "reserved_segments": value["reserved_segments"],
                "validation_pending": value["validation_pending"],
                "limit_seconds": value["buffer_limit_seconds"],
                "limit_bytes": value["buffer_limit_bytes"],
                "gaps_detected": value["gaps_detected"],
                "overlaps_detected": value["overlaps_detected"],
                "pts_resets_detected": value["pts_resets_detected"],
                "format_changes_detected": value["format_changes_detected"],
                "free_bytes": value["free_bytes"],
                "retention_state": value["retention_state"],
                "removed_segments": value["removed_segments"],
                "removed_bytes": value["removed_bytes"],
            }
        except CaptureServiceError as exc:
            return JSONResponse(status_code=503, content={"detail": exc.category})

    @router.post("/api/v1/capture/start")
    async def start():
        try:
            await service.start_manual()
            return await asyncio.to_thread(service.status)
        except CaptureServiceError as exc:
            return JSONResponse(status_code=409, content={"detail": exc.category})

    @router.post("/api/v1/capture/stop")
    async def stop():
        await service.stop()
        return await asyncio.to_thread(service.status)

    @router.get("/api/v1/capture/segments")
    async def segments():
        return {"segments": await asyncio.to_thread(service.segments)}

    @router.post("/api/v1/capture/clips", status_code=202)
    async def create_local_clip(body: LocalClipInput):
        if local_clips is None:
            return JSONResponse(status_code=503, content={"detail": "rendering_unavailable"})
        try:
            if body.mode == "LAST_SECONDS":
                job = await local_clips.request_last(body.request_key, body.duration)
            else:
                if not all((body.broadcaster_id, body.stream_id, body.epoch, body.timeline_group)):
                    return JSONResponse(status_code=400, content={"detail": "invalid_event_window"})
                if (
                    body.event_pts is None
                    or body.before_seconds is None
                    or body.after_seconds is None
                ):
                    return JSONResponse(status_code=400, content={"detail": "invalid_event_window"})
                job = await local_clips.request_event(
                    request_key=body.request_key,
                    broadcaster_id=body.broadcaster_id,
                    stream_id=body.stream_id,
                    epoch=body.epoch,
                    timeline_group=body.timeline_group,
                    event_pts=body.event_pts,
                    before_seconds=body.before_seconds,
                    after_seconds=body.after_seconds,
                )
            return {"job": public_job(job)}
        except RenderError as exc:
            category = exc.category
            status = 409 if category in {"queue_full", "idempotency_conflict"} else 400
            return JSONResponse(status_code=status, content={"detail": category})

    @router.get("/api/v1/capture/jobs")
    async def render_jobs():
        jobs = await local_clips.list() if local_clips else []
        return {"jobs": [public_job(job) for job in jobs]}

    @router.get("/api/v1/capture/jobs/{job_id}")
    async def render_job(job_id: str):
        job = (
            await local_clips.get(job_id)
            if local_clips and re.fullmatch(r"[0-9a-f]{32}", job_id)
            else None
        )
        if not job:
            return JSONResponse(status_code=404, content={"detail": "job_not_found"})
        return {"job": public_job(job)}

    @router.post("/api/v1/capture/jobs/{job_id}/cancel")
    async def cancel_render(job_id: str):
        if not local_clips or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            return JSONResponse(status_code=409, content={"detail": "job_not_cancellable"})
        if not await local_clips.cancel(job_id):
            return JSONResponse(status_code=409, content={"detail": "job_not_cancellable"})
        return {"job": public_job(await local_clips.get(job_id))}

    return router
