"""模型配置接口：会话身份读写，服务令牌只读生效值。"""

import re
import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request

from app.core.dependencies import CurrentPrincipal, SessionCookie
from app.core.errors import AppError
from app.core.mutations import WritePrincipal
from app.core.protocol import Envelope, success
from app.core.security import token_digest
from app.model_settings.schemas import (
    ConnectionTestData,
    EffectiveModelsData,
    ModelSettingsData,
    ModelSettingsPatch,
    RuntimeConnection,
)
from app.model_settings.service import (
    read_effective_models,
    read_model_settings,
    reset_model_settings,
    write_model_settings,
)

router = APIRouter(prefix="/api/v1/settings/models", tags=["settings"])

SERVICE_BEARER = re.compile(r"Bearer ([A-Za-z0-9_.:-]{32,512})", re.I)
SERVICE_ACTOR = "service"


def _service_actor(request: Request, authorization: str | None) -> str | None:
    """与 relay 一致的服务令牌模式：Bearer + sha256 摘要 + 常数时间比较。

    未配置 ``AF_SERVICE_MODEL_SETTINGS_TOKEN`` 时服务身份不可用，请求继续走会话。
    """
    configured = request.app.state.settings.service_model_settings_token
    match = SERVICE_BEARER.fullmatch(authorization or "")
    if match is None:
        return None
    if configured is None:
        raise AppError(
            401, "UNAUTHENTICATED", "服务身份未启用", headers={"WWW-Authenticate": "Bearer"}
        )
    presented = token_digest(match[1])
    if not secrets.compare_digest(presented, token_digest(configured.get_secret_value())):
        raise AppError(
            401, "UNAUTHENTICATED", "服务令牌无效", headers={"WWW-Authenticate": "Bearer"}
        )
    return SERVICE_ACTOR


def model_reader(
    request: Request,
    token: SessionCookie,
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    """运行时接口同时接受服务身份与登录会话。"""
    actor = _service_actor(request, authorization)
    if actor is not None:
        return actor
    return request.app.state.sessions.authenticate(token).user_id


ModelReader = Annotated[str, Depends(model_reader)]


@router.get("", response_model=Envelope[ModelSettingsData])
def model_settings(request: Request, principal: CurrentPrincipal):
    return success(
        request.state.request_id,
        read_model_settings(request.app.state.session_factory, request.app.state.settings),
    )


@router.put("", response_model=Envelope[ModelSettingsData])
def update_model_settings(request: Request, principal: WritePrincipal, body: ModelSettingsPatch):
    return success(
        request.state.request_id,
        write_model_settings(
            request.app.state.session_factory,
            request.app.state.settings,
            body,
            principal.user_id,
        ),
    )


@router.post("/reset", response_model=Envelope[ModelSettingsData])
def reset(request: Request, principal: WritePrincipal):
    return success(
        request.state.request_id,
        reset_model_settings(request.app.state.session_factory, request.app.state.settings),
    )


@router.get("/effective", response_model=Envelope[EffectiveModelsData])
def effective(request: Request, actor: ModelReader):
    """AgentArts 运行时拉取的轻量接口，不需要 Cookie。"""
    return success(
        request.state.request_id,
        read_effective_models(request.app.state.session_factory, request.app.state.settings),
    )


@router.get("/runtime", response_model=Envelope[dict[str, RuntimeConnection]])
def runtime_settings(request: Request, authorization: Annotated[str | None, Header()] = None):
    from app.model_settings.service import runtime_connections

    if _service_actor(request, authorization) is None:
        raise AppError(401, "UNAUTHENTICATED", "需要服务身份")
    return success(
        request.state.request_id,
        runtime_connections(request.app.state.session_factory, request.app.state.settings),
    )


@router.post("/{purpose}/test", response_model=Envelope[ConnectionTestData])
def connection_test(
    request: Request, principal: WritePrincipal, purpose: Literal["vision", "chat", "embedding"]
):
    from app.model_settings.service import test_connection

    return success(
        request.state.request_id,
        test_connection(request.app.state.session_factory, request.app.state.settings, purpose),
    )
