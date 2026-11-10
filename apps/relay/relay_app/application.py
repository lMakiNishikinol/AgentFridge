import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

import anyio
from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fridge_bridge.contracts import (
    BusinessResult,
    ClaimInput,
    ErrorBody,
    GrantRegistration,
    Heartbeat,
    Renewal,
    ResultSubmission,
    RevokeInput,
)
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException

from relay_app.config import Settings
from relay_app.db import create_database
from relay_app.errors import RelayError
from relay_app.mcp_app import create_mcp_app
from relay_app.service import RelayService

logger = logging.getLogger("agentfridge.relay")


def error_body(request_id, code, message):
    return BusinessResult(
        ok=False, request_id=request_id, data=None, error=ErrorBody(code=code, message=message)
    ).model_dump(mode="json")


class BoundaryMiddleware:
    """Bound JSON, authenticate MCP before the SDK, and never log secrets/payloads."""

    def __init__(self, app, service, settings):
        self.app, self.service, self.settings = app, service, settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        headers = Headers(scope=scope)
        started = time.monotonic()
        status = 500

        async def respond(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] += [
                    (b"x-request-id", request_id.encode()),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                ]
            await send(message)

        try:
            # Host is checked independently from SDK Origin/DNS protection.
            from urllib.parse import urlsplit

            try:
                host = urlsplit("//" + headers.get("host", "")).hostname
            except ValueError:
                raise RelayError(400, "HOST_REJECTED", "Host is not allowed") from None
            if host not in self.settings.allowed_hosts:
                raise RelayError(400, "HOST_REJECTED", "Host is not allowed")
            origin = headers.get("origin")
            if origin is not None and origin not in self.settings.allowed_origins:
                raise RelayError(403, "ORIGIN_REJECTED", "Origin is not allowed")
            limit = (
                self.settings.max_result_bytes
                if scope["path"].endswith("/result")
                else self.settings.max_request_bytes
            )
            body = bytearray()
            while True:
                part = await receive()
                if part["type"] == "http.disconnect":
                    return
                body.extend(part.get("body", b""))
                if len(body) > limit:
                    raise RelayError(413, "BODY_TOO_LARGE", "Request exceeds the JSON limit")
                if not part.get("more_body", False):
                    break
            sent = False

            async def replay():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            if scope["path"].rstrip("/") == "/mcp":
                scope["state"]["relay_grant_id"] = await anyio.to_thread.run_sync(
                    self.service.authenticate, headers.get("authorization"), "grant"
                )
            await self.app(scope, replay, respond)
        except RelayError as exc:
            await JSONResponse(
                error_body(request_id, exc.code, exc.message), status_code=exc.status
            )(scope, receive, respond)
        except Exception:
            await JSONResponse(
                error_body(request_id, "INTERNAL_ERROR", "Relay request failed"), status_code=500
            )(scope, receive, respond)
        finally:
            # Exclude arbitrary paths, query strings, headers and exception traces.
            logger.info(
                json.dumps(
                    {
                        "request_id": request_id,
                        "status": status,
                        "duration_ms": round((time.monotonic() - started) * 1000),
                    }
                )
            )


def create_app(settings=None):
    settings = settings or Settings()
    engine, sessions = create_database(settings)
    service = RelayService(sessions, settings)
    mcp_app = create_mcp_app(service, settings)

    @asynccontextmanager
    async def lifespan(app):
        try:
            async with mcp_app.router.lifespan_context(mcp_app):
                yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="AgentFridge Relay", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.state.service, app.state.sessions, app.state.settings = service, sessions, settings
    app.add_middleware(BoundaryMiddleware, service=service, settings=settings)

    @app.exception_handler(RelayError)
    async def relay_error(request, exc):
        return JSONResponse(
            error_body(request.state.request_id, exc.code, exc.message), status_code=exc.status
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse(
            error_body(
                request.state.request_id, "VALIDATION_ERROR", "Request does not match the schema"
            ),
            status_code=422,
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, exc):
        return JSONResponse(
            error_body(
                request.state.request_id, "DATABASE_UNAVAILABLE", "Relay database unavailable"
            ),
            status_code=503,
        )

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse(
            error_body(request.state.request_id, "HTTP_ERROR", "HTTP request rejected"),
            status_code=exc.status_code,
        )

    def ok(request, data):
        return BusinessResult(
            ok=True, request_id=request.state.request_id, data=data, error=None
        ).model_dump(mode="json")

    def coordinator(request: Request):
        return service.authenticate(request.headers.get("authorization"), "coordinator")

    def connector(request: Request):
        return service.authenticate(request.headers.get("authorization"), "connector")

    @app.get("/health")
    def health():
        return {"status": "alive", "service": "relay"}

    @app.get("/ready")
    def ready():
        with engine.connect() as db:
            if (
                db.scalar(text("SELECT version_num FROM relay_alembic_version"))
                != "20261109_relay_pg_0001"
            ):
                raise RelayError(
                    503, "MIGRATION_REQUIRED", "Apply relay migrations before starting"
                )
        return {"status": "ready", "service": "relay"}

    @app.post("/bridge/v1/grants")
    def register(
        body: GrantRegistration, request: Request, identity: Annotated[str, Depends(coordinator)]
    ):
        return ok(request, service.register(identity, body))

    @app.post("/bridge/v1/commands/claim")
    async def claim(
        body: ClaimInput, request: Request, identity: Annotated[str, Depends(connector)]
    ):
        while True:
            finished, delivery = await anyio.to_thread.run_sync(service.claim_step, identity, body)
            if finished:
                return (
                    ok(request, delivery.model_dump(mode="json"))
                    if delivery
                    else Response(status_code=204)
                )
            if await request.is_disconnected():
                return Response(status_code=499)
            await asyncio.sleep(settings.poll_seconds)

    @app.post("/bridge/v1/commands/{command_id}/renew")
    def renew(
        command_id: str,
        body: Renewal,
        request: Request,
        identity: Annotated[str, Depends(connector)],
    ):
        return ok(request, service.renew(identity, command_id, body))

    @app.post("/bridge/v1/commands/{command_id}/result")
    def result(
        command_id: str,
        body: ResultSubmission,
        request: Request,
        identity: Annotated[str, Depends(connector)],
    ):
        return ok(request, service.submit(identity, command_id, body))

    @app.post("/bridge/v1/heartbeats")
    def heartbeat(body: Heartbeat, request: Request, identity: Annotated[str, Depends(connector)]):
        return ok(request, service.heartbeat(identity, body))

    @app.post("/bridge/v1/grants/{grant_id}/revoke")
    def revoke(
        grant_id: str,
        body: RevokeInput,
        request: Request,
        identity: Annotated[str, Depends(coordinator)],
    ):
        return ok(request, service.revoke(identity, grant_id, body))

    @app.get("/bridge/v1/commands/by-execution/{execution_id}")
    def status(execution_id: str, request: Request, identity: Annotated[str, Depends(coordinator)]):
        return ok(request, service.status(identity, execution_id))

    # Mount last: the SDK owns /mcp, JSON-RPC, negotiation and structured tool results.
    app.mount("/", mcp_app)
    return app
