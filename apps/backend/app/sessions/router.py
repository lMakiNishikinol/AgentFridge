from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response

from app.core.dependencies import SessionCookie, require_origin
from app.core.protocol import Envelope, success
from app.sessions.schemas import LoginInput, LogoutData, SessionData

router = APIRouter(prefix="/api/v1/session", tags=["session"])


@router.post("", status_code=201, response_model=Envelope[SessionData])
def login(
    body: LoginInput,
    request: Request,
    response: Response,
    _origin: Annotated[None, Depends(require_origin)],
):
    settings = request.app.state.settings
    result = request.app.state.sessions.login(
        body.account,
        body.password.get_secret_value(),
        request.client.host if request.client else "unknown",
        request.cookies.get(settings.cookie_name),
    )
    response.set_cookie(
        settings.cookie_name,
        result.token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/api/v1",
    )
    return success(request.state.request_id, result.data)


@router.get("", response_model=Envelope[SessionData])
def get_session(request: Request, token: SessionCookie):
    return success(
        request.state.request_id,
        request.app.state.sessions.current(token),
    )


@router.post("/logout", response_model=Envelope[LogoutData])
def logout(
    request: Request,
    response: Response,
    _origin: Annotated[None, Depends(require_origin)],
    token: SessionCookie,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    settings = request.app.state.settings
    request.app.state.sessions.logout(token, csrf_token)
    response.delete_cookie(
        settings.cookie_name,
        path="/api/v1",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return success(request.state.request_id, LogoutData())
