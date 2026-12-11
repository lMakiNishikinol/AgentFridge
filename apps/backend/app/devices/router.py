import re
from typing import Annotated, Literal

from anyio import to_thread
from fastapi import APIRouter, File, Form, Header, Request, UploadFile
from pydantic import AwareDatetime, Field, ValidationError

from app.core.dependencies import CurrentPrincipal
from app.core.errors import AppError
from app.core.mutations import OperationKey, WritePrincipal
from app.core.protocol import DTO, Envelope, success
from app.devices.confirmation import (
    FoodListAccepted,
    FoodListConfirmation,
    PendingFoodList,
    current_food_list,
    queue_food_list,
)
from app.devices.contracts import (
    Digest,
    EdgeEventMetadata,
    EventAccepted,
    EventResolution,
    FoodEvent,
    FoodEventPage,
    Identifier,
)
from app.devices.ports import FrameUpload, validate_frame_uploads
from app.devices.service import authenticate_device, get_event, list_events, resolve_event
from app.media.service import MAX_PHOTO_BYTES, MEDIA_TYPES, verify_photo

router = APIRouter(prefix="/api/v1", tags=["devices"])


Pixel = Annotated[int, Field(strict=True, ge=0)]


class CropSource(DTO):
    event_id: Identifier
    crop_frame_id: Identifier
    captured_at: AwareDatetime
    source_frame_id: Identifier
    source_width: Annotated[int, Field(strict=True, gt=0, le=16384)]
    source_height: Annotated[int, Field(strict=True, gt=0, le=16384)]
    source_sha256: Digest
    source_media_type: Literal["image/jpeg", "image/png", "image/webp"]
    source_digest_basis: Literal["frame.image"]
    crop_xyxy: tuple[Pixel, Pixel, Pixel, Pixel]

    def validate_manifest(self, metadata: EdgeEventMetadata):
        frame = metadata.frames[0]
        x0, y0, x1, y1 = self.crop_xyxy
        if (
            self.event_id != metadata.event_id
            or self.crop_frame_id != frame.frame_id
            or self.captured_at != frame.captured_at
            or not (0 <= x0 < x1 <= self.source_width and 0 <= y0 < y1 <= self.source_height)
            or (x1 - x0, y1 - y0) != (frame.width, frame.height)
        ):
            raise ValueError("SOURCE_INTEGRITY_INVALID")


def _validate_upload(metadata, filename, content, media_type, source):
    if media_type not in MEDIA_TYPES.values():
        raise AppError(415, "VALIDATION_ERROR", "图片格式不受支持")
    # Decode and validate the complete single image (including pixel and byte budgets).
    with_image = verify_photo(content, media_type)
    try:
        validate_frame_uploads(
            metadata.frames, [FrameUpload(filename, with_image.body, media_type)]
        )
        if source is not None:
            source.validate_manifest(metadata)
    except ValueError as exc:
        raise AppError(422, "VALIDATION_ERROR", "单图内容或来源与事件清单不符") from exc


@router.post("/food-events", status_code=202, response_model=Envelope[EventAccepted])
async def accept_food_event(
    request: Request,
    key: OperationKey,
    metadata: Annotated[str, Form(max_length=65536)],
    files: Annotated[list[UploadFile], File()],
    source: Annotated[str | None, Form(max_length=8192)] = None,
    observed_event_version: Annotated[int, Form(ge=0, le=1000)] = 0,
    authorization: Annotated[str | None, Header()] = None,
):
    match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{32,128})", authorization or "", re.I)
    if not match:
        raise AppError(
            401, "UNAUTHENTICATED", "需要设备 Bearer 凭据", headers={"WWW-Authenticate": "Bearer"}
        )
    if len(files) != 1:
        raise AppError(422, "VALIDATION_ERROR", "每个设备事件只接受一张裁剪图")
    file = files[0]
    try:
        try:
            manifest = EdgeEventMetadata.model_validate_json(metadata)
            provenance = CropSource.model_validate_json(source) if source is not None else None
        except ValidationError as exc:
            raise AppError(422, "VALIDATION_ERROR", "设备事件清单或来源字段不合法") from exc
        crop = await file.read(MAX_PHOTO_BYTES + 1)
        await to_thread.run_sync(
            _validate_upload, manifest, file.filename, crop, file.content_type, provenance
        )
    finally:
        await file.close()

    # 凭据在这里换成可信绑定；真正的校验、幂等、版本守卫与落库由接收端端口负责。
    binding = await to_thread.run_sync(
        authenticate_device, request.app.state.session_factory, match[1]
    )
    receiver = request.app.state.edge_events

    def persist():
        return receiver.receive(
            binding=binding,
            metadata=manifest,
            files=[FrameUpload(manifest.frames[0].frame_id, crop, file.content_type)],
            idempotency_key=key,
            observed_event_version=observed_event_version,
            request_id=request.state.request_id,
            source=provenance.model_dump(mode="json") if provenance is not None else None,
        )

    return success(request.state.request_id, await to_thread.run_sync(persist))


@router.get("/food-events", response_model=Envelope[FoodEventPage])
def food_events(
    request: Request,
    principal: CurrentPrincipal,
    limit: Annotated[int, Field(ge=1, le=100)] = 20,
    offset: Annotated[int, Field(ge=0)] = 0,
    state: Literal["queued", "recognizing", "waiting_user", "resolved", "rejected"] | None = None,
):
    page = list_events(
        request.app.state.session_factory,
        principal.household_id,
        limit=limit,
        offset=offset,
        state=state,
    )
    return success(request.state.request_id, page)


@router.get("/food-events/{event_id}", response_model=Envelope[FoodEvent])
def food_event(request: Request, principal: CurrentPrincipal, event_id: Identifier):
    event = get_event(request.app.state.session_factory, principal.household_id, event_id)
    return success(request.state.request_id, event)


@router.post("/food-events/{event_id}/resolve", response_model=Envelope[FoodEvent])
def confirm_food_event(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    event_id: Identifier,
    body: EventResolution,
):
    event = resolve_event(request.app.state.session_factory, principal, event_id, body, key)
    # 事务已提交：唤醒 /api/v1/updates 的 SSE 连接，而不是只等下一次轮询。
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, event)


@router.get(
    "/food-events/{event_id}/food-list-confirmation", response_model=Envelope[PendingFoodList]
)
def read_food_list_confirmation(
    request: Request, principal: CurrentPrincipal, event_id: Identifier
):
    binding = current_food_list(request.app.state.session_factory, principal.household_id, event_id)
    return success(request.state.request_id, binding)


@router.post(
    "/food-events/{event_id}/food-list-confirmation", response_model=Envelope[FoodListAccepted]
)
def submit_food_list_confirmation(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    event_id: Identifier,
    body: FoodListConfirmation,
):
    accepted = queue_food_list(request.app.state.session_factory, principal, event_id, body, key)
    return success(request.state.request_id, accepted)
