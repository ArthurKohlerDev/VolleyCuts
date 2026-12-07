"""Loopback controls for the optional local learning memory."""

from pydantic import BaseModel, Field
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from volleycuts.learning.repository import LearningError

BUSY_MESSAGE = (
    "Treine ou altere o modelo apenas entre análises. Aguarde a VOD atual ou pare o bot LIVE."
)


class ActivateInput(BaseModel):
    model_id: str | None = Field(default=None, max_length=80)


class AnnotationInput(BaseModel):
    clip_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    offset_seconds: float = Field(ge=0, le=86400)
    kind: str = Field(default="MISSED_RALLY", max_length=20)
    note: str | None = Field(default=None, max_length=300)


def learning_router(service, busy=lambda: False):
    router = APIRouter(prefix="/api/v1/learning")

    def unavailable():
        if busy():
            return JSONResponse(
                status_code=409, content={"detail": "learning_busy", "message": BUSY_MESSAGE}
            )
        return None

    def failure(error):
        return JSONResponse(
            status_code=409,
            content={"detail": error.category, "message": error.message},
        )

    @router.get("/status")
    async def status():
        return service.status()

    @router.post("/train")
    async def train():
        blocked = unavailable()
        if blocked:
            return blocked
        try:
            model = service.train()
        except LearningError as error:
            return failure(error)
        return {"model": model, "status": service.status()}

    @router.post("/activate")
    async def activate(body: ActivateInput):
        blocked = unavailable()
        if blocked:
            return blocked
        try:
            active = service.activate(body.model_id)
        except LearningError as error:
            return failure(error)
        return {"active": active, "status": service.status()}

    @router.post("/revert")
    async def revert():
        blocked = unavailable()
        if blocked:
            return blocked
        try:
            service.revert()
        except LearningError as error:
            return failure(error)
        return {"status": service.status()}

    @router.post("/annotations")
    async def annotation(body: AnnotationInput):
        try:
            value = service.annotate_rally(
                body.clip_id, body.offset_seconds, kind=body.kind, note=body.note
            )
        except LearningError as error:
            return failure(error)
        return {"annotation": value}

    return router
