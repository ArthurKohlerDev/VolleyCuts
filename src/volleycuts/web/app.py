"""Local HTTP presentation layer."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from volleycuts.core.config import Settings, load_settings
from volleycuts.core.logging import configure_logging
from volleycuts.storage.database import initialize_database


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(config.log_dir, config.log_level)
        try:
            initialize_database(config.data_dir)
        except Exception:
            logging.getLogger("volleycuts.web").error("Database initialization failed")
            raise
        yield

    app = FastAPI(title=config.name, version=config.version, lifespan=lifespan)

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
