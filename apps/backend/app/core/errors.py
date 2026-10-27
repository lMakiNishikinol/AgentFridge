import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.core.protocol import Envelope, ErrorBody

logger = logging.getLogger("agentfridge.errors")


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, *, details=None, headers=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers or {}


def error_response(request_id: str, error: AppError) -> JSONResponse:
    body = Envelope(
        ok=False,
        request_id=request_id,
        data=None,
        error=ErrorBody(code=error.code, message=error.message, details=error.details),
    )
    return JSONResponse(
        status_code=error.status,
        content=body.model_dump(mode="json"),
        headers={
            **error.headers,
            "X-Request-Id": request_id,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(request: Request, error: AppError):
        return error_response(request.state.request_id, error)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        fields = [
            {"location": [str(item)[:64] for item in entry["loc"]], "type": entry["type"]}
            for entry in error.errors()[:20]
        ]
        return error_response(
            request.state.request_id,
            AppError(422, "VALIDATION_ERROR", "请求字段不符合接口规范", details={"fields": fields}),
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        messages = {
            400: ("VALIDATION_ERROR", "请求不合法"),
            401: ("UNAUTHENTICATED", "请先登录"),
            403: ("FORBIDDEN", "没有访问权限"),
            404: ("NOT_FOUND", "资源不存在"),
            405: ("VALIDATION_ERROR", "请求方法不支持"),
            413: ("VALIDATION_ERROR", "请求体超过大小限制"),
        }
        code, message = messages.get(error.status_code, ("VALIDATION_ERROR", "请求无法处理"))
        return error_response(
            request.state.request_id,
            AppError(error.status_code, code, message, headers=error.headers),
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, error: SQLAlchemyError):
        logger.error("database_unavailable", extra={"exception_type": type(error).__name__})
        return error_response(
            request.state.request_id,
            AppError(503, "UPSTREAM_UNAVAILABLE", "数据库暂不可用，请稍后重试"),
        )

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception):
        logger.error(
            "unexpected_error",
            extra={"request_id": request.state.request_id, "exception_type": type(error).__name__},
        )
        return error_response(
            request.state.request_id,
            AppError(500, "INTERNAL_ERROR", "服务暂时无法处理请求"),
        )
