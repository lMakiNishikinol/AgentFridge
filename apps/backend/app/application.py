from contextlib import asynccontextmanager

import httpx
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.chat.router import router as chat_router
from app.core.config import BACKEND_ROOT, Settings
from app.core.errors import AppError, register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.protocol import Envelope, success
from app.db.session import create_database
from app.devices.router import router as devices_router
from app.inventory.router import router as inventory_router
from app.jobs.router import router as tasks_router
from app.jobs.updates import router as updates_router
from app.media.router import router as media_router
from app.night_learning.router import router as meal_occasions_router
from app.profile.router import router as profile_router
from app.profile.schemas import DefaultReference
from app.recipes.router import router as recipes_router
from app.sessions.router import router as sessions_router
from app.sessions.service import SessionService


def create_app(settings: Settings | None = None, *, configure_logs=True) -> FastAPI:
    settings = settings or Settings()
    if configure_logs:
        configure_logging(settings.log_level)
    engine, session_factory = create_database(settings)
    schema_head = ScriptDirectory.from_config(
        Config(str(BACKEND_ROOT / "alembic.ini"))
    ).get_current_head()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Connection-pooled transport for later adapters; no cloud calls on startup/probes.
        with httpx.Client(
            timeout=httpx.Timeout(30, connect=5, pool=5),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            follow_redirects=False,
        ) as client:
            app.state.http_client = client
            try:
                yield
            finally:
                engine.dispose()

    app = FastAPI(
        title="AgentFridge API",
        version="0.1.0",
        description="Contract v0.1 foundation; only registered routes are implemented.",
        lifespan=lifespan,
        docs_url="/docs" if settings.env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.env != "production" else None,
        responses={
            status: {"model": Envelope[None], "description": "v0.1 error envelope"}
            for status in (400, 401, 403, 404, 405, 409, 413, 415, 422, 429, 500, 503)
        },
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.sessions = SessionService(session_factory, settings)
    app.state.active_streams = 0
    app.state.health_reference = DefaultReference.model_validate_json(
        settings.health_reference_file.read_text(encoding="utf-8")
    )
    register_error_handlers(app)
    app.include_router(sessions_router)
    app.include_router(inventory_router)
    app.include_router(tasks_router)
    app.include_router(devices_router)
    app.include_router(updates_router)
    app.include_router(media_router)
    app.include_router(profile_router)
    app.include_router(recipes_router)
    app.include_router(meal_occasions_router)
    app.include_router(chat_router)

    @app.get("/healthz", tags=["operations"], response_model=Envelope[dict[str, str]])
    def health(request: Request):
        return success(request.state.request_id, {"status": "alive"})

    @app.get("/readyz", tags=["operations"], response_model=Envelope[dict[str, str]])
    def ready(request: Request):
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            # A fresh DB without migrations is not ready to accept authenticated requests.
            current_revision = connection.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            ).scalar_one_or_none()
            if current_revision != schema_head:
                raise AppError(503, "UPSTREAM_UNAVAILABLE", "数据库结构尚未升级到当前版本")
        return success(request.state.request_id, {"status": "ready", "database": "ok"})

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-Request-Id",
            "X-CSRF-Token",
            "Idempotency-Key",
            "X-Contract-Version",
        ],
        expose_headers=["X-Request-Id"],
    )
    app.add_middleware(RequestContextMiddleware, settings=settings)
    return app
