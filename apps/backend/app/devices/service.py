"""设备凭据认证、设备事件读取与人工补录。"""

from decimal import Decimal

from sqlalchemy import select

from app.core.errors import AppError
from app.core.mutations import audit, mutate, require_version
from app.core.security import new_id, token_digest, utcnow
from app.devices.contracts import (
    DeviceBinding,
    EventResolution,
    FoodEvent,
    FoodEventPage,
    FoodEventSummary,
)
from app.devices.models import EdgeDevice, ReceivedEdgeEvent
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job
from app.media.models import EdgeEventMedia

EDGE_JOB_KIND = "edge_initial"
MAX_LOT_QUANTITY = Decimal("99999999999999.9999")


def authenticate_device(sessions, token: str) -> DeviceBinding:
    """把设备 Bearer 凭据换成可信绑定；设备事件 JSON 永远不能自带身份。"""
    with sessions() as db:
        row = db.execute(
            select(EdgeDevice.id, EdgeDevice.household_id).where(
                EdgeDevice.token_digest == token_digest(token)
            )
        ).one_or_none()
    if row is None:
        raise AppError(403, "FORBIDDEN", "设备凭据无效或已撤销")
    return DeviceBinding(device_id=row.id, household_id=row.household_id)


def edge_media_ref(db, receipt_id: str) -> str | None:
    """已签发的媒体记录 id；历史回执没有媒体记录时由调用方退回回执 id。"""
    return db.scalar(select(EdgeEventMedia.id).where(EdgeEventMedia.receipt_id == receipt_id))


def _find_event(db, household_id: str, event_id: str) -> ReceivedEdgeEvent:
    event = db.scalar(
        select(ReceivedEdgeEvent).where(
            ReceivedEdgeEvent.household_id == household_id,
            ReceivedEdgeEvent.event_id == event_id,
        )
    )
    if event is None:
        raise AppError(404, "NOT_FOUND", "设备事件不存在")
    return event


def event_detail(event, job, media_ref: str | None = None) -> FoodEvent:
    frame = event.manifest["frames"][0]
    image = {
        "frame_id": frame["frame_id"],
        "media_ref": media_ref or event.id,
        "sha256": frame["sha256"],
    }
    if event.resolution is not None:
        return FoodEvent(
            **{**event.resolution, "event_version": event.event_version}, images=[image]
        )
    state = {"queued": "queued", "running": "recognizing"}.get(job.state, "waiting_user")
    model = event.processing_result or {}
    observation = (model.get("vision_result") or {}).get("response") or {}
    gaps = (job.result or {}).get("missing_fields", [])
    questions = [
        {
            "field": field,
            "question": f"请确认 {field}",
        }
        for field in gaps[:30]
    ]
    if (job.result or {}).get("stage") == "food_evidence_needed":
        for index, food in enumerate((model.get("vision_result") or {}).get("foods") or []):
            if len(questions) >= 30:
                break
            if food.get("status") == "uncertain":
                questions.append(
                    {
                        "field": f"items.{index}.name",
                        "question": f"请补充第 {index + 1} 项的名称或重新拍摄",
                        "choices": food.get("alternatives", []),
                    }
                )
    if state == "waiting_user" and not questions:
        questions = [{"field": "food_identity", "question": "请人工确认食品名称和数量"}]
    items = [
        {"name": item["name"], "quantity": item["quantity"], "unit": item["unit"]}
        for item in observation.get("items", [])
        if item["name"]
    ]
    return FoodEvent(
        event_id=event.event_id,
        event_version=event.event_version,
        state=state,
        direction=event.manifest["direction"],
        items=items,
        questions=questions,
        inference_run_id=event.id if job.attempt else None,
        resolution_source=None,
        images=[image],
    )


def get_event(sessions, household_id: str, event_id: str) -> FoodEvent:
    with sessions() as db:
        event = _find_event(db, household_id, event_id)
        return event_detail(event, db.get(Job, event.task_id), edge_media_ref(db, event.id))


def resolve_event(sessions, principal, event_id: str, body: EventResolution, key: str):
    if len(body.items) != 1 or body.items[0].quantity is None:
        raise AppError(422, "VALIDATION_ERROR", "请确认单件食品、数量和单位")
    item = body.items[0]
    amount = Decimal(item.quantity)

    def apply(db, home):
        event = _find_event(db, home.id, event_id)
        job = db.get(Job, event.task_id, with_for_update=True)
        require_version(1 if event.resolution else 0, body.expected_event_version, "food_event")
        processing = event.processing_result or {}
        if processing.get(
            "vision_handoff_state"
        ) == "waiting_food_list_confirmation" or processing.get("food_list_confirmation"):
            raise AppError(409, "VERSION_CONFLICT", "多件食品须通过整份清单确认库存")
        if event.resolution or job.state not in {"waiting_user", "failed"}:
            raise AppError(409, "VERSION_CONFLICT", "设备事件尚在识别或已确认")
        media_ref = edge_media_ref(db, event.id)
        before_event = event_detail(event, job, media_ref).model_dump(mode="json")
        before_error = job.error
        if item.lot_id is None:
            if body.direction == "out":
                raise AppError(422, "VALIDATION_ERROR", "取出食品必须选择原库存批次")
            lot = FoodLot(
                id=new_id("lot"),
                household_id=home.id,
                name=item.name,
                category="unknown",
                quantity=amount,
                unit=item.unit,
                stored_at=utcnow(),
                information_gaps=["category", "nutrition", "expiry"],
            )
            before_quantity = None
            db.add(lot)
            db.flush()
        else:
            lot = db.scalar(
                select(FoodLot).where(
                    FoodLot.id == item.lot_id,
                    FoodLot.removed_at.is_(None),
                    FoodLot.household_id == home.id,
                )
            )
            if lot is None:
                raise AppError(404, "NOT_FOUND", "库存批次不存在")
            if lot.name != item.name or lot.unit != item.unit or lot.quantity is None:
                raise AppError(409, "VERSION_CONFLICT", "库存批次的名称、数量或单位不匹配")
            before_quantity = lot.quantity
            lot.quantity += amount if body.direction == "in" else -amount
            if not 0 <= lot.quantity <= MAX_LOT_QUANTITY:
                raise AppError(409, "VERSION_CONFLICT", "该取放动作超出批次数量范围")
            lot.version += 1
        home.inventory_version += 1
        db.add(
            InventoryAdjustment(
                id=new_id("adjust"),
                household_id=home.id,
                lot_id=lot.id,
                actor_id=principal.user_id,
                quantity_before=before_quantity,
                quantity_after=lot.quantity,
                unit_before=lot.unit if before_quantity is not None else None,
                unit_after=lot.unit,
                delta=lot.quantity - (before_quantity or 0),
                reason=f"设备事件人工确认 {event.event_id}",
                created_at=utcnow(),
            )
        )
        # 版本写回：人工补录把事件推进到下一版本，迟到的识图结果因此对不上版本。
        event.event_version += 1
        event.resolution = {
            "event_id": event.event_id,
            "event_version": event.event_version,
            "state": "resolved",
            "direction": body.direction,
            "items": [{**item.model_dump(mode="json"), "lot_id": lot.id}],
            "questions": [],
            "inference_run_id": event.id if job.attempt else None,
            "resolution_source": "manual",
        }
        job.state = "succeeded"
        job.error = None
        job.result = {
            "reply": "取放已确认",
            "domain": "device",
            "stage": "inventory_applied",
            "result_ref": event.id,
            "review_status": "not_required",
            "missing_fields": [],
        }
        result = event_detail(event, job, media_ref).model_dump(mode="json")
        audit(
            db,
            principal,
            f"edge:{event.id}",
            {**before_event, "job_error": before_error},
            result,
            f"设备事件人工确认 {event.event_id}",
        )
        return result

    return mutate(
        sessions, principal, key, f"edge.resolve:{event_id}", body.model_dump(mode="json"), apply
    )

def _event_summary(event: ReceivedEdgeEvent, job: Job | None) -> FoodEventSummary:
    """列表项状态与详情接口 derive 方式一致：已确认看 resolution，否则看任务状态。"""
    if event.resolution is not None:
        state = event.resolution.get("state", "resolved")
        direction = event.resolution.get("direction", "ambiguous")
        item_count = len(event.resolution.get("items") or [])
    else:
        state = {"queued": "queued", "running": "recognizing"}.get(
            job.state if job is not None else "queued", "waiting_user"
        )
        direction = event.manifest.get("direction", "ambiguous")
        observation = (event.processing_result or {}).get("vision_result", {}).get("response") or {}
        item_count = len([item for item in observation.get("items", []) if item.get("name")])
    return FoodEventSummary(
        event_id=event.event_id,
        event_version=event.event_version,
        state=state,
        direction=direction,
        item_count=min(item_count, 100),
        received_at=event.received_at,
        images=[],
    )


def list_events(
    sessions, household_id: str, *, limit: int, offset: int, state: str | None = None
) -> FoodEventPage:
    """事件列表：状态由任务/确认结果派生，先过滤再分页，避免页内条数不一致。"""
    with sessions() as db:
        events = (
            db.execute(
                select(ReceivedEdgeEvent)
                .where(ReceivedEdgeEvent.household_id == household_id)
                .order_by(ReceivedEdgeEvent.received_at.desc(), ReceivedEdgeEvent.id.desc())
            )
            .scalars()
            .all()
        )
        items = []
        for event in events:
            summary = _event_summary(event, db.get(Job, event.task_id))
            if state is None or summary.state == state:
                items.append(summary)
        return FoodEventPage(items=items[offset : offset + limit], total=len(items))
