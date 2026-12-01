"""Loopback controls for the managed capture service."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from volleycuts.capture.dependencies import diagnostics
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


def capture_router(service):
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

    return router
