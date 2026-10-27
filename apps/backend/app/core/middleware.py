import logging
import re
from time import perf_counter
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException

from app.core.errors import AppError, error_response
from app.core.logging import request_id_context
from app.core.security import new_id

logger = logging.getLogger("agentfridge.http")
REQUEST_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")


class RequestContextMiddleware:
    """Pure ASGI: trace/security headers without buffering uploads or SSE responses."""

    def __init__(self, app, settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        proposed_id = headers.get("x-request-id", "")
        request_id = proposed_id if REQUEST_ID.fullmatch(proposed_id) else new_id("req")
        scope.setdefault("state", {})["request_id"] = request_id
        context_token = request_id_context.set(request_id)
        started = perf_counter()
        status = 500

        async def send_with_headers(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Request-Id"] = request_id
                response_headers["X-Content-Type-Options"] = "nosniff"
                response_headers["Referrer-Policy"] = "no-referrer"
                if scope["path"].startswith("/api/"):
                    response_headers["Cache-Control"] = "no-store"
            await send(message)

        limit = self.settings.max_request_bytes
        if scope["path"].startswith("/api/v1/session"):
            limit = min(limit, 4096)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(413)
            return message

        try:
            try:
                host = urlsplit("//" + headers.get("host", "")).hostname
            except ValueError:
                host = None
            if host not in self.settings.allowed_hosts:
                response = error_response(
                    request_id, AppError(400, "VALIDATION_ERROR", "请求主机不受信任")
                )
                return await response(scope, receive, send_with_headers)
            length = headers.get("content-length")
            if length is not None and (not length.isdigit() or int(length) > limit):
                response = error_response(
                    request_id,
                    AppError(
                        413 if length.isdigit() else 400,
                        "VALIDATION_ERROR",
                        "请求体大小不合法",
                    ),
                )
                return await response(scope, receive, send_with_headers)
            await self.app(scope, limited_receive, send_with_headers)
        finally:
            route = scope.get("route")
            logger.info(
                "http_request",
                extra={
                    "method": scope["method"],
                    "path": getattr(route, "path", scope["path"][:120]),
                    "status": status,
                    "duration_ms": round((perf_counter() - started) * 1000, 2),
                },
            )
            request_id_context.reset(context_token)
