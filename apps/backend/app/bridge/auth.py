"""本地业务通道的服务令牌鉴权。

与 connector 的 `AF_CONNECTOR_BUSINESS_TOKEN`（≥32 字符，Bearer）同一模型：本通道没有
浏览器会话与 CSRF 语义，调用方是持有服务令牌的本地 connector 进程。令牌未配置时按
不可用处理，绝不退化为匿名放行。
"""

import secrets
from typing import Annotated

from fastapi import Depends, Header, Request

from app.core.errors import AppError

_UNAUTHENTICATED = {"WWW-Authenticate": "Bearer"}


def require_service_token(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    configured = request.app.state.settings.connector_business_token
    if configured is None:
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "本地业务服务令牌未配置")
    scheme, _, presented = (authorization or "").partition(" ")
    candidate = presented.strip()
    if scheme.lower() != "bearer" or not candidate:
        raise AppError(401, "UNAUTHENTICATED", "需要服务令牌", headers=_UNAUTHENTICATED)
    if not secrets.compare_digest(candidate, configured.get_secret_value()):
        raise AppError(401, "UNAUTHENTICATED", "服务令牌无效", headers=_UNAUTHENTICATED)


ServiceToken = Annotated[None, Depends(require_service_token)]
