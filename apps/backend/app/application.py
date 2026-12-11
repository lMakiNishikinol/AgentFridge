import asyncio
from contextlib import asynccontextmanager

import httpx
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.bridge.router import router as bridge_router
from app.chat.router import router as chat_router
from app.core.config import BACKEND_ROOT, Settings
from app.core.errors import AppError, register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.protocol import Envelope, success
from app.db.session import create_database
from app.devices.router import router as devices_router
from app.experiments.router import router as experiments_router
from app.integration.agentarts_runtime import build_cloud_runtime
from app.integration.edge_events import PostgresEdgeEventReceiver
from app.inventory.router import router as inventory_router
from app.jobs.router import router as tasks_router
from app.jobs.updates import UpdateNotifier
from app.jobs.updates import router as updates_router
from app.media.grants import router as media_grants_router
from app.media.router import router as media_router
from app.model_settings.router import router as model_settings_router
from app.night.router import router as night_router
from app.night_learning.router import router as meal_occasions_router
from app.profile.router import router as profile_router
from app.profile.schemas import DefaultReference
from app.proposals.router import router as proposals_router
from app.recipes.router import router as recipes_router
from app.sessions.router import router as sessions_router
from app.sessions.service import SessionService


def _open_agentarts_client(settings: Settings) -> httpx.AsyncClient | None:
    """按需创建 AgentArts 调用用的异步客户端；未启用时不建连接池。

    超时统一取 ``AF_AGENTARTS_TIMEOUT``（适配器内部发请求时还会再传同一个值）。
    同步的 ``app.state.http_client`` 属于另一个连接池，异步路径不能复用。
    """
    if not settings.agentarts_enabled:
        return None
    if not settings.agentarts_endpoint or not settings.agentarts_region:
        # Settings 构造期已校验；这里兜住绕过校验的组装路径（如 model_copy 覆盖字段），
        # 保证缺配置只在启动期明确失败，而不是带病启动后在请求路径报错。
        raise RuntimeError(
            "AF_AGENTARTS_ENABLED=true 时必须配置 AF_AGENTARTS_ENDPOINT 与 AF_AGENTARTS_REGION"
        )
    return httpx.AsyncClient(
        timeout=httpx.Timeout(settings.agentarts_timeout),
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        follow_redirects=False,
    )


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
        # SSE 写事务提交后的即时唤醒：工作线程通过该循环唤醒空闲的事件流。
        app.state.updates_notifier.bind(asyncio.get_running_loop())
        # 云端运行时在此装配：关闭时是 DisabledCloudRuntime，启用时与异步连接池同生命周期；
        # 启动与探针都不发起云端调用。worker 通过 app.state.cloud_runtime 取同一实例。
        cloud_client: httpx.AsyncClient | None = None
        try:
            cloud_client = _open_agentarts_client(settings)
            app.state.cloud_runtime = build_cloud_runtime(settings, client=cloud_client)
            # Connection-pooled transport for later adapters; no cloud calls on startup/probes.
            with httpx.Client(
                timeout=httpx.Timeout(30, connect=5, pool=5),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                follow_redirects=False,
            ) as client:
                app.state.http_client = client
                yield
        finally:
            # 客户端由本次装配创建，必须在这里关闭；适配器自己不持有所有权。
            if cloud_client is not None:
                await cloud_client.aclose()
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
    # 就绪探针读取同一份迁移头，便于替身引擎在不连库时校验探针分支。
    app.state.schema_head = schema_head
    app.state.session_factory = session_factory
    app.state.sessions = SessionService(session_factory, settings)
    app.state.active_streams = 0
    app.state.updates_notifier = UpdateNotifier()
    # 真实设备事件接收端：替换预留的 DisabledEdgeEventReceiver。
    app.state.edge_events = PostgresEdgeEventReceiver(session_factory, app.state.updates_notifier)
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
    # R01 媒体授权动态来源：服务令牌鉴权，供云端运行时按 media_ref 取字节。
    app.include_router(media_grants_router)
    app.include_router(profile_router)
    app.include_router(recipes_router)
    app.include_router(meal_occasions_router)
    app.include_router(chat_router)
    app.include_router(model_settings_router)
    app.include_router(proposals_router)
    # 探索配方实验区：候选版本、试做、评分与转菜谱历史。
    app.include_router(experiments_router)
    # 本地 connector 下行通道：服务令牌鉴权，不属于 Web 会话语义。
    app.include_router(bridge_router)
    # ⑤ 夜间证据批：同样走服务令牌，供 A 的调度读取真实证据正文。
    app.include_router(night_router)

    @app.get("/healthz", tags=["operations"], response_model=Envelope[dict[str, str]])
    def health(request: Request):
        return success(request.state.request_id, {"status": "alive"})

    @app.get("/readyz", tags=["operations"], response_model=Envelope[dict[str, str]])
    def ready(request: Request):
        state = request.app.state
        with state.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            # A fresh DB without migrations is not ready to accept authenticated requests.
            current_revision = connection.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            ).scalar_one_or_none()
            if current_revision != state.schema_head:
                raise AppError(503, "UPSTREAM_UNAVAILABLE", "数据库结构尚未升级到当前版本")
        return success(
            request.state.request_id,
            {
                "status": "ready",
                "database": "ok",
                # 只报告是否接上以及端点；AK/SK、令牌等凭据不进响应体。
                "cloud_runtime": "enabled" if settings.agentarts_enabled else "disabled",
                "cloud_runtime_endpoint": settings.agentarts_endpoint or "",
            },
        )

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
