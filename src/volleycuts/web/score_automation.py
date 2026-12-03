"""Explicit loopback controls and review metadata for experimental score automation."""

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


class ScoreAutomationInput(BaseModel):
    enabled: bool = False
    threshold: int = Field(default=60, ge=40, le=100)
    experimental: bool = False


def score_automation_router(service):
    router = APIRouter()

    @router.get("/api/v1/score-automation/status")
    async def status():
        return service.status()

    @router.get("/api/v1/score-automation/candidates")
    async def candidates(limit: int = Query(default=100, ge=1, le=500)):
        return {"candidates": service.repo.list(limit)}

    @router.put("/api/v1/score-automation/config")
    async def configure(body: ScoreAutomationInput):
        try:
            config = await service.configure(**body.model_dump())
            return {
                "config": config,
                "status": service.status(),
            }
        except ValueError as error:
            category = str(error)
            allowed = {
                "invalid_threshold",
                "experimental_threshold_requires_explicit_enable",
                "capture_consent_required",
                "buffer_must_be_at_least_60_seconds",
                "calibrated_score_detector_required",
            }
            return JSONResponse(
                status_code=409,
                content={"detail": category if category in allowed else "automation_unavailable"},
            )

    return router
