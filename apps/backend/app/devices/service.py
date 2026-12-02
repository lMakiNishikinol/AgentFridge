"""Authenticate the device and commit the source, crop, receipt and job together."""

import json
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import or_, select

from app.core.errors import AppError
from app.core.mutations import audit, mutate, require_version
from app.core.security import new_id, token_digest, utcnow
from app.devices.contracts import EdgeEventMetadata, EventAccepted, EventResolution, FoodEvent
from app.devices.models import EdgeDevice, ReceivedEdgeEvent
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job
from app.sessions.models import Household

EDGE_JOB_KIND = "edge_initial"
MAX_LOT_QUANTITY = Decimal("99999999999999.9999")
PUBLIC_EVENT_ERRORS = {
    "INVALID_INPUT": "图片或识图输入无效，请人工标注或关联原事件补拍",
    "MODEL_TIMEOUT": "本次识图超时，请人工标注或关联原事件补拍",
    "INITIAL_RESULT_UNKNOWN": "首次识图结果未知，请通过原事件人工补充",
    "INVALID_MODEL_JSON": "识图结果格式无效，请通过原事件人工补充",
    "VISION_CALL_FAILED": "本次识图调用失败，请通过原事件人工补充",
    "ANALYSIS_FAILED": "本次食品分析失败，请核对原事件资料",
    "DEVICE_PROCESSING_FAILED": "设备事件处理未完成，请通过原事件人工补充",
}


def _public_event_error(job):
    code = (job.error or {}).get("code") if job is not None else None
    if code not in PUBLIC_EVENT_ERRORS:
        code = "DEVICE_PROCESSING_FAILED"
    return {"code": code, "message": PUBLIC_EVENT_ERRORS[code]}


def _event_questions(event, job, model, observation):
    """Project hints from the same validated observation into existing W05 questions."""
    questions = []
    if (
        observation.get("event_id") == event.event_id
        and observation.get("inference_run_id") == event.id
        and observation.get("observed_event_version") == 0
    ):
        for index, food in enumerate((model.get("vision_result") or {}).get("foods", [])):
            hint = food.get("reshoot_hint")
            if isinstance(hint, str) and hint.strip():
                questions.append(
                    {
                        "field": f"items.{index}.reshoot_hint",
                        "question": hint.strip()[:255],
                    }
                )
    for field in (job.result or {}).get("missing_fields", []):
        questions.append({"field": field, "question": f"请确认 {field}"})
    if not questions:
        questions = [{"field": "food_identity", "question": "请人工确认食品名称和数量"}]
    return questions[:30]


def receive_edge_event(
    sessions,
    *,
    token: str,
    key: str,
    request_id: str,
    metadata: EdgeEventMetadata,
    source: dict | None,
    crop: bytes,
) -> EventAccepted:
    manifest = metadata.model_dump(mode="json")
    canonical = json.dumps([manifest, source], sort_keys=True, separators=(",", ":"))
    # The manifest's digest already binds the validated crop bytes.
    digest = sha256(canonical.encode()).hexdigest()
    credential = token_digest(token)
    with sessions.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        household_id = db.scalar(
            select(EdgeDevice.household_id).where(EdgeDevice.token_digest == credential)
        )
        if household_id is None:
            raise AppError(403, "FORBIDDEN", "设备凭据无效或已撤销")
        db.get(Household, household_id, with_for_update=True)
        device = db.scalar(
            select(EdgeDevice)
            .where(EdgeDevice.token_digest == credential, EdgeDevice.household_id == household_id)
            .with_for_update()
        )
        if device is None:
            raise AppError(403, "FORBIDDEN", "设备凭据无效或已撤销")
        previous = db.scalars(
            select(ReceivedEdgeEvent).where(
                ReceivedEdgeEvent.household_id == household_id,
                or_(
                    ReceivedEdgeEvent.event_id == metadata.event_id,
                    (ReceivedEdgeEvent.device_id == device.id)
                    & (ReceivedEdgeEvent.idempotency_key == key),
                ),
            )
        ).all()
        if previous:
            row = previous[0]
            if (
                len(previous) != 1
                or row.device_id != device.id
                or row.idempotency_key != key
                or row.payload_hash != digest
            ):
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "设备事件或幂等键对应了不同内容")
            return EventAccepted(
                event_id=row.event_id, event_version=0, task_id=row.task_id, state="queued"
            )
        event_id = new_id("edge")
        task_id = new_id("task")
        db.add(
            Job(
                id=task_id,
                household_id=device.household_id,
                request_id=request_id,
                kind=EDGE_JOB_KIND,
                dedupe_key=f"{EDGE_JOB_KIND}:{event_id}",
                state="queued",
                payload_ref=event_id,
            )
        )
        db.flush()
        db.add(
            ReceivedEdgeEvent(
                id=event_id,
                task_id=task_id,
                device_id=device.id,
                household_id=device.household_id,
                event_id=metadata.event_id,
                idempotency_key=key,
                payload_hash=digest,
                manifest=manifest,
                source=source,
                crop=crop,
            )
        )
        return EventAccepted(
            event_id=metadata.event_id, event_version=0, task_id=task_id, state="queued"
        )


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


def event_detail(event, job) -> FoodEvent:
    frame = event.manifest["frames"][0]
    image = {"frame_id": frame["frame_id"], "media_ref": event.id, "sha256": frame["sha256"]}
    task = {"task_id": event.task_id, "task_state": job.state if job is not None else None}
    if event.resolution is not None:
        return FoodEvent(**event.resolution, images=[image], **task)
    # A failure is not a request for confirmation; never mask it as waiting_user.
    state = {"queued": "queued", "running": "recognizing", "waiting_user": "waiting_user"}.get(
        job.state if job is not None else None, "failed"
    )
    model = event.processing_result or {}
    observation = (model.get("vision_result") or {}).get("response") or {}
    questions = _event_questions(event, job, model, observation) if state == "waiting_user" else []
    items = [
        {"name": item["name"], "quantity": item["quantity"], "unit": item["unit"]}
        for item in observation.get("items", [])
        if item["name"]
    ]
    return FoodEvent(
        event_id=event.event_id,
        event_version=0,
        state=state,
        direction=event.manifest["direction"],
        items=items,
        questions=questions,
        inference_run_id=event.id if job is not None and job.attempt else None,
        resolution_source=None,
        images=[image],
        error=_public_event_error(job) if state == "failed" else None,
        **task,
    )


def get_event(sessions, household_id: str, event_id: str) -> FoodEvent:
    with sessions() as db:
        event = _find_event(db, household_id, event_id)
        return event_detail(event, db.get(Job, event.task_id))


def resolve_event(sessions, principal, event_id: str, body: EventResolution, key: str):
    if len(body.items) != 1 or body.items[0].quantity is None:
        raise AppError(422, "VALIDATION_ERROR", "请确认单件食品、数量和单位")
    item = body.items[0]
    amount = Decimal(item.quantity)

    def apply(db, home):
        event = _find_event(db, home.id, event_id)
        job = db.get(Job, event.task_id, with_for_update=True)
        require_version(1 if event.resolution else 0, body.expected_event_version, "food_event")
        if event.resolution or job.state not in {"waiting_user", "failed"}:
            raise AppError(409, "VERSION_CONFLICT", "设备事件尚在识别或已确认")
        before_event = event_detail(event, job).model_dump(mode="json")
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
        event.resolution = {
            "event_id": event.event_id,
            "event_version": 1,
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
        result = event_detail(event, job).model_dump(mode="json")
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
