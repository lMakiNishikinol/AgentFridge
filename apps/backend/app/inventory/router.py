from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.core.dependencies import CurrentPrincipal
from app.core.errors import AppError
from app.core.mutations import OperationKey, WritePrincipal
from app.core.protocol import Envelope, success
from app.inventory.schemas import (
    InventoryData,
    InventoryQuery,
    LotCorrection,
    LotCorrectionData,
    LotRemoval,
    LotRemovalData,
)
from app.inventory.service import correct_lot, list_inventory, remove_lot
from app.media.service import MAX_PHOTO_BYTES, verify_photo

router = APIRouter(prefix="/api/v1", tags=["inventory"])


@router.get("/inventory", response_model=Envelope[InventoryData])
def inventory(
    request: Request, principal: CurrentPrincipal, query: Annotated[InventoryQuery, Query()]
):
    data = list_inventory(
        request.app.state.session_factory, principal.household_id, query, request.app.state.settings
    )
    return success(request.state.request_id, data)


@router.post("/inventory/{lot_id}/corrections", response_model=Envelope[LotCorrectionData])
def correction(
    request: Request, principal: WritePrincipal, key: OperationKey, lot_id: str, body: LotCorrection
):
    data = correct_lot(
        request.app.state.session_factory,
        request.app.state.settings,
        principal,
        lot_id,
        body,
        [],
        key,
    )
    return success(request.state.request_id, data)


@router.post("/inventory/{lot_id}/corrections/photos", response_model=Envelope[LotCorrectionData])
async def correction_photos(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    lot_id: str,
    metadata: Annotated[str, Form(max_length=16384)],
    files: Annotated[list[UploadFile], File()],
):
    if not 1 <= len(files) <= 3:
        raise AppError(422, "VALIDATION_ERROR", "需上传 1—3 张图片")
    try:
        body = LotCorrection.model_validate_json(metadata)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    photos = []
    for file in files:
        try:
            raw = await file.read(MAX_PHOTO_BYTES + 1)
            photos.append(await to_thread.run_sync(verify_photo, raw, file.content_type))
        finally:
            await file.close()
    data = await to_thread.run_sync(
        correct_lot,
        request.app.state.session_factory,
        request.app.state.settings,
        principal,
        lot_id,
        body,
        photos,
        key,
    )
    return success(request.state.request_id, data)


@router.post("/inventory/{lot_id}/removal", response_model=Envelope[LotRemovalData])
def removal(
    request: Request, principal: WritePrincipal, key: OperationKey, lot_id: str, body: LotRemoval
):
    data = remove_lot(request.app.state.session_factory, principal, lot_id, body, key)
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, data)
