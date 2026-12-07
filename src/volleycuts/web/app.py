"""Local HTTP presentation layer."""

import logging
import asyncio

from starlette.requests import Request as StarletteRequest
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from volleycuts.core.config import Settings, load_settings
from volleycuts.core.logging import configure_logging
from volleycuts.clips.manager import ClipManager
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.monitor import MonitorRepository
from volleycuts.storage.credentials import DPAPIStore
from volleycuts.storage.capture import CaptureStore
from volleycuts.capture.service import CaptureService
from volleycuts.capture.rendering import LocalClipService
from volleycuts.twitch.client import TwitchClient
from volleycuts.twitch.session import AuthSession
from volleycuts.twitch.monitor import MonitorSupervisor
from volleycuts.web.auth import router_for
from volleycuts.web.monitor import monitor_router
from volleycuts.web.clips import router_for_clips
from volleycuts.web.capture import capture_router
from volleycuts.vision.service import VisionService
from volleycuts.storage.vision import VisionRepository
from volleycuts.web.vision import vision_router
from volleycuts.web.score_automation import score_automation_router
from volleycuts.scoring.service import ScoreAutomationService
from volleycuts.scoring.repository import AutomationRepository
from volleycuts.storage.bot import BotRepository
from volleycuts.core.bot import BotCoordinator
from volleycuts.web.bot import bot_router
from volleycuts.web.local_storage import storage_router
from volleycuts.vod.service import VodService
from volleycuts.web.vod import vod_router
from volleycuts.learning.repository import LearningRepository
from volleycuts.learning.service import LearningService
from volleycuts.web.learning import learning_router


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


def create_app(
    settings: Settings | None = None, auth_session: AuthSession | None = None
) -> FastAPI:
    config = settings if settings is not None else load_settings()
    redirect = f"http://localhost:{config.port}/api/v1/twitch/auth/callback"
    session = auth_session or AuthSession(DPAPIStore(config.data_dir), TwitchClient(), redirect)
    supervisor = MonitorSupervisor(
        MonitorRepository(config.data_dir / "volleycuts.sqlite3"), session
    )

    clip_manager = ClipManager(
        ClipRepository(config.data_dir / "volleycuts.sqlite3"), session, supervisor, config.data_dir
    )
    capture_service = CaptureService(
        CaptureStore(config.data_dir / "volleycuts.sqlite3"),
        supervisor,
        config.data_dir,
        environment=config.environment,
    )
    local_clips = LocalClipService(
        capture_service,
        ClipRepository(config.data_dir / "volleycuts.sqlite3"),
        config.data_dir,
    )
    supervisor.event_sink = capture_service.on_monitor_event
    vision = VisionService(
        capture_service, VisionRepository(config.data_dir / "volleycuts.sqlite3")
    )
    automation = ScoreAutomationService(
        capture_service,
        vision,
        local_clips,
        AutomationRepository(config.data_dir / "volleycuts.sqlite3"),
    )

    bot = BotCoordinator(
        supervisor,
        capture_service,
        vision,
        automation,
        BotRepository(config.data_dir / "volleycuts.sqlite3"),
    )
    learning = LearningService(LearningRepository(config.data_dir / "volleycuts.sqlite3"))
    vod = VodService(
        local_clips,
        vision.repo,
        busy=lambda: (
            bot.requested
            or capture_service.state in {"STARTING", "CAPTURING", "RECONNECTING", "STOPPING"}
            or capture_service.config()["enabled"]
            or vision.config.enabled
            or automation.repo.config()["enabled"]
            or bool(local_clips.jobs.active())
        ),
        learning=learning,
    )
    resource_lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            configure_logging(config.log_dir, config.log_level)
            initialize_database(config.data_dir)
            bot.repo.recover_startup()
            await session.start()
            await supervisor.start_app()
            await clip_manager.start()
            await capture_service.start()
            await local_clips.start()
            await vision.start_app()
            await automation.start()
            await bot.start_app()
            await vod.start_app()
        except Exception:
            logging.getLogger("volleycuts.web").error("Database initialization failed")
            raise RuntimeError("Application startup failed") from None
        logging.getLogger("volleycuts.web").info("Application started")
        try:
            yield
        except Exception:
            raise RuntimeError("Application shutdown failed") from None
        finally:
            failed = False
            for service in (
                vod,
                bot,
                automation,
                vision,
                local_clips,
                capture_service,
                clip_manager,
                supervisor,
                session,
            ):
                try:
                    await service.close()
                except Exception:
                    failed = True
                    logging.getLogger("volleycuts.web").error("Service shutdown failed")
            logging.getLogger("volleycuts.web").info("Application stopped")
            if failed:
                raise RuntimeError("Application shutdown failed") from None

    app = SafeFastAPI(title=config.name, version=config.version, lifespan=lifespan)
    app.state.monitor = supervisor
    app.state.clips = clip_manager
    app.state.capture = capture_service
    app.include_router(
        router_for(session, config.port, lambda: supervisor.stop(reason="account_disconnected"))
    )
    app.include_router(monitor_router(supervisor))
    app.include_router(router_for_clips(clip_manager, learning))
    app.state.local_clips = local_clips
    app.include_router(storage_router(local_clips))
    app.include_router(capture_router(capture_service, local_clips))
    app.state.vision = vision
    app.include_router(vision_router(vision))
    app.state.score_automation = automation
    app.state.bot = bot
    app.state.vod = vod
    app.state.learning = learning

    def learning_busy():
        return (
            vod.active
            or bot.requested
            or capture_service.state in {"STARTING", "CAPTURING", "RECONNECTING", "STOPPING"}
        )

    app.include_router(vod_router(vod, session))
    app.include_router(bot_router(bot))
    app.include_router(score_automation_router(automation, lambda: bot.requested))
    app.include_router(learning_router(learning, learning_busy))

    @app.middleware("http")
    async def local_security(request: StarletteRequest, call_next):
        path = request.url.path
        if path == "/" or path.startswith(
            (
                "/static/",
                "/api/v1/twitch/",
                "/api/v1/monitor/",
                "/api/v1/clips",
                "/api/v1/capture/",
                "/api/v1/vision/",
                "/api/v1/score-automation/",
                "/api/v1/bot/",
                "/api/v1/vod/",
                "/api/v1/learning/",
            )
        ):
            expected = "127.0.0.1" if config.port == 80 else f"127.0.0.1:{config.port}"
            hosts = request.headers.getlist("host")
            origin = request.headers.get("origin")
            callback_host = "localhost" if config.port == 80 else f"localhost:{config.port}"
            valid_hosts = {expected}
            if path == "/api/v1/twitch/auth/callback" and request.method == "GET":
                valid_hosts.add(callback_host)
            if (
                len(hosts) != 1
                or hosts[0] not in valid_hosts
                or (origin is not None and origin != f"http://{expected}")
            ):
                return JSONResponse(
                    status_code=403, content={"detail": "Requisição não autorizada"}
                )
            if request.method not in {"GET", "HEAD"}:
                if (
                    origin != f"http://{expected}"
                    or request.headers.get("content-type", "").split(";")[0].strip().lower()
                    != "application/json"
                ):
                    return JSONResponse(
                        status_code=403, content={"detail": "Requisição não autorizada"}
                    )
        if (
            bot.requested
            and request.method not in {"GET", "HEAD"}
            and path.startswith(
                (
                    "/api/v1/monitor/",
                    "/api/v1/capture/",
                    "/api/v1/vision/",
                    "/api/v1/score-automation/",
                    "/api/v1/learning/",
                )
            )
        ):
            return JSONResponse(
                status_code=409,
                content={
                    "detail": "bot_owns_controls",
                    "message": "Pare o bot antes de alterar os controles técnicos. A captura atual foi preservada.",
                },
            )
        resource_mutation = request.method not in {"GET", "HEAD"} and path.startswith(
            (
                "/api/v1/bot/",
                "/api/v1/capture/",
                "/api/v1/vision/",
                "/api/v1/score-automation/",
                "/api/v1/monitor/",
                "/api/v1/clips/local-storage",
                "/api/v1/vod/",
                "/api/v1/learning/",
            )
        )
        if resource_mutation:
            async with resource_lock:
                if vod.active and not path.startswith("/api/v1/vod/"):
                    return JSONResponse(
                        status_code=409,
                        content={
                            "detail": "vod_resource_busy",
                            "message": "Cancele ou aguarde a análise VOD antes de usar o modo LIVE ou alterar o armazenamento.",
                        },
                    )
                response = await call_next(request)
        else:
            response = await call_next(request)
        if path == "/" or path.startswith(
            (
                "/static/",
                "/api/v1/twitch/",
                "/api/v1/monitor/",
                "/api/v1/clips",
                "/api/v1/capture/",
                "/api/v1/vision/",
                "/api/v1/score-automation/",
                "/api/v1/bot/",
                "/api/v1/vod/",
                "/api/v1/learning/",
            )
        ):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Validation errors can otherwise echo credential-like input in the response.
        return JSONResponse(status_code=422, content={"detail": "Requisição inválida"})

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
