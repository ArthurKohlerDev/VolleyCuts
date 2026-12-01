"""Local, read-only diagnostics while the capture pipeline is under development."""

import asyncio

from fastapi import APIRouter

from volleycuts.capture.dependencies import diagnostics


def capture_router():
    router = APIRouter()

    @router.get("/api/v1/capture/dependencies")
    async def dependencies():
        return {"dependencies": await asyncio.to_thread(diagnostics)}

    return router
