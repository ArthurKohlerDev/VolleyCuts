"""Loopback-only recognition and in-memory calibration controls."""

import asyncio

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import Field

from volleycuts.vision.models import InputModel, Profile, VisionConfig, VisionError


class CalibrationInput(InputModel):
    frame_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    profile: Profile
    save: bool = False


def vision_router(service):
    router = APIRouter()

    def failure(exc):
        code = (
            409
            if exc.category
            in {"profile_uncalibrated", "preview_expired", "preview_media_unavailable"}
            else 503
        )
        return JSONResponse(status_code=code, content={"detail": exc.category})

    @router.get("/api/v1/vision/dependencies")
    async def dependencies():
        return {"dependencies": await asyncio.to_thread(service.dependencies)}

    @router.get("/api/v1/vision/config")
    async def config():
        value = await asyncio.to_thread(service.repo.config)
        return {"config": value.model_dump()}

    @router.put("/api/v1/vision/config")
    async def update(body: VisionConfig):
        try:
            await service.update_config(body)
            return {"config": body.model_dump()}
        except VisionError as exc:
            return failure(exc)

    @router.get("/api/v1/vision/status")
    async def status():
        return service.status()

    @router.get("/api/v1/vision/profiles")
    async def profiles():
        rows = await asyncio.to_thread(service.repo.profiles)
        return {"profiles": [p.model_dump() for p in rows]}

    @router.get("/api/v1/vision/events")
    async def events(limit: int = Query(default=100, ge=1, le=500)):
        return {"events": await asyncio.to_thread(service.repo.events, limit)}

    @router.get("/api/v1/vision/preview")
    async def preview():
        try:
            return await service.preview()
        except VisionError as exc:
            return failure(exc)

    @router.post("/api/v1/vision/calibrate")
    async def calibrate(body: CalibrationInput):
        try:
            return await service.calibrate(body.frame_id, body.profile, body.save)
        except VisionError as exc:
            return failure(exc)

    @router.post("/api/v1/vision/start")
    async def start():
        try:
            await service.start()
            return service.status()
        except VisionError as exc:
            return failure(exc)

    @router.post("/api/v1/vision/stop")
    async def stop():
        await service.stop()
        return service.status()

    return router
