from typing import Annotated

from fastapi import Depends, Header, Request, Security
from fastapi.security import APIKeyCookie

from app.core.errors import AppError
from app.core.security import Principal

session_cookie = APIKeyCookie(
    name="agentfridge_session", scheme_name="CookieSession", auto_error=False
)
SessionCookie = Annotated[str | None, Security(session_cookie)]


def require_origin(request: Request, origin: Annotated[str | None, Header()] = None) -> None:
    # Configured external origins are authoritative; Host/forwarded headers are not.
    if origin not in request.app.state.settings.allowed_origins:
        raise AppError(403, "FORBIDDEN", "请求来源不受信任")


def current_principal(request: Request, token: SessionCookie) -> Principal:
    return request.app.state.sessions.authenticate(token)


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
