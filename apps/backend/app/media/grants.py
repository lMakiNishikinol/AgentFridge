"""R01 媒体授权的动态来源。

静态 `AGENTFRIDGE_DEV_REGISTRY` 只能承载固定媒体引用，逐事件的裁剪图必须由后端
按 `media_ref` 签发：媒体记录的 id 就是签发给边缘端的 `media_ref`，摘要与字节
分别来自 `edge_event_media.digest` 与 `received_edge_events.crop`。
"""

import secrets

from fastapi import APIRouter, Header, Request, Response
from sqlalchemy import select

from app.core.errors import AppError
from app.core.security import token_digest
from app.media.models import EdgeEventMedia
from app.media.service import read_photo

router = APIRouter(prefix="/api/v1/service/media", tags=["service-media"])


def _service(request: Request, authorization: str | None) -> None:
    configured = request.app.state.settings.service_media_token
    if configured is None:
        raise AppError(401, "UNAUTHENTICATED", "服务身份未启用")
    if not authorization or not authorization.startswith("Bearer "):
        raise AppError(401, "UNAUTHENTICATED", "服务令牌缺失")
    if not secrets.compare_digest(
        token_digest(authorization[7:]), token_digest(configured.get_secret_value())
    ):
        raise AppError(401, "UNAUTHENTICATED", "服务令牌无效")


@router.get("/{media_ref}")
def grant(
    media_ref: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _service(request, authorization)
    with request.app.state.session_factory() as db:
        media = db.scalar(select(EdgeEventMedia).where(EdgeEventMedia.id == media_ref))
        if media is None:
            raise AppError(404, "NOT_FOUND", "媒体不存在")
    base = str(request.base_url).rstrip("/")
    return {
        "media_ref": media.id,
        "url": f"{base}/api/v1/service/media/{media.id}/bytes",
        "sha256": media.digest,
        "media_type": media.media_type,
    }


@router.get("/{media_ref}/bytes", response_class=Response)
def media_bytes(
    media_ref: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    _service(request, authorization)
    with request.app.state.session_factory() as db:
        media = db.scalar(select(EdgeEventMedia).where(EdgeEventMedia.id == media_ref))
        if media is None:
            raise AppError(404, "NOT_FOUND", "媒体不存在")
        household_id = media.household_id
    body, media_type = read_photo(
        request.app.state.session_factory, request.app.state.settings, household_id, media_ref
    )
    return Response(content=body, media_type=media_type)
