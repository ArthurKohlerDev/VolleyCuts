"""Local HTTP presentation layer."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from volleycuts.core.config import Settings, load_settings
from volleycuts.core.logging import configure_logging
from volleycuts.storage.database import initialize_database


class SafeFastAPI(FastAPI):
    """Prevent handled HTTP failures from reaching Uvicorn's traceback logger."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return
        response_started = False

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await super().__call__(scope, receive, tracked_send)
        except Exception:
            logging.getLogger("volleycuts.web").error("Unexpected application error")
            # Starlette may re-raise after emitting its generic 500 response.
            # A response already started cannot be replaced.
            if not response_started:
                response = JSONResponse(
                    status_code=500, content={"detail": "Internal server error"}
                )
                await response(scope, receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            configure_logging(config.log_dir, config.log_level)
            initialize_database(config.data_dir)
        except Exception:
            logging.getLogger("volleycuts.web").error("Database initialization failed")
            raise RuntimeError("Application startup failed") from None
        logging.getLogger("volleycuts.web").info("Application started")
        try:
            yield
        except Exception:
            raise RuntimeError("Application shutdown failed") from None
        finally:
            logging.getLogger("volleycuts.web").info("Application stopped")

    app = SafeFastAPI(title=config.name, version=config.version, lifespan=lifespan)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger("volleycuts.web").error("Unexpected application error")
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/version")
    def app_version() -> dict[str, str]:
        return {"version": config.version}

    return app
