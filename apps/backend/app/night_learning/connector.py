"""Execute the private read capability over the existing authenticated relay lease."""

from secrets import token_hex

import httpx
from fridge_bridge.contracts import (
    NIGHT_READ_TOOL,
    BusinessResult,
    ClaimInput,
    Delivery,
    ErrorBody,
    Heartbeat,
    ResultSubmission,
    digest,
)
from fridge_bridge.night_transport import NightReadTool, NightReadToolResult

from app.core.errors import AppError
from app.core.security import utcnow
from app.db.operations import Operation
from app.db.transactions import run_transaction
from app.night_learning.models import NightPlanningContext
from app.night_learning.service import lock_household, planning_scope, read_learning


def execute_read(sessions, household_id, delivery: Delivery):
    def read(db):
        lock_household(db, household_id)
        receipt_key = digest([NIGHT_READ_TOOL, delivery.command_id, delivery.payload_hash])
        old = db.get(Operation, receipt_key)
        if old is not None:
            return old.response
        if delivery.tool != NIGHT_READ_TOOL or delivery.execution_not_after <= utcnow():
            raise AppError(403, "FORBIDDEN", "读取工具不在当前连接器授权范围")
        ctx = db.get(NightPlanningContext, delivery.context_id)
        if (
            ctx is None
            or ctx.household_id != household_id
            or ctx.task_id != delivery.task_id
            or ctx.expires_at <= utcnow()
        ):
            raise AppError(403, "FORBIDDEN", "当前任务的夜间学习读取未授权")
        business = NightReadTool.model_validate(delivery.arguments)
        arguments = (sessions, household_id, delivery.task_id, ctx.principal_id)
        if business.action == "scope":
            data = NightReadToolResult(scope=planning_scope(*arguments, delivery.context_id))
        else:
            if business.read.context_id != delivery.context_id:
                raise AppError(403, "FORBIDDEN", "读取上下文与授予不一致")
            data = NightReadToolResult(
                learning=read_learning(*arguments, business.view_role, business.read)
            )
        result = BusinessResult(
            ok=True,
            request_id=delivery.request_id,
            data=data.model_dump(mode="json"),
            error=None,
        ).model_dump(mode="json")
        db.add(
            Operation(
                id=receipt_key,
                household_id=household_id,
                payload_hash=delivery.payload_hash,
                response=result,
            )
        )
        return result

    try:
        return BusinessResult.model_validate(run_transaction(sessions, read))
    except AppError as exc:
        return BusinessResult(
            ok=False,
            request_id=delivery.request_id,
            data=None,
            error=ErrorBody(code=exc.code, message=exc.message),
        )


def poll_read(
    client: httpx.Client,
    settings,
    sessions,
    consumer_id,
    *,
    other_tools=(),
    dispatch=None,
):
    """One leased read tick. An existing connector may delegate only this tool to execute_read."""
    capabilities = [*other_tools, NIGHT_READ_TOOL]
    if other_tools and dispatch is None:
        raise ValueError("Additional capabilities require a dispatcher")
    headers = {"Authorization": f"Bearer {settings.connector_token.get_secret_value()}"}

    def post(path, payload):
        response = client.post(
            f"{settings.relay_url}/bridge/v1/{path}",
            headers=headers,
            json=payload.model_dump(mode="json"),
        )
        response.raise_for_status()
        return response

    post(
        "heartbeats",
        Heartbeat(
            consumer_id=consumer_id,
            capabilities=capabilities,
            backend_ready=True,
        ),
    )
    claim = post(
        "commands/claim",
        ClaimInput(
            claim_id=token_hex(16),
            consumer_id=consumer_id,
            wait_seconds=settings.poll_wait_seconds,
        ),
    )
    if claim.status_code == 204:
        return False
    delivery = Delivery.model_validate(claim.json()["data"])
    if delivery.tool != NIGHT_READ_TOOL and dispatch is None:
        raise ValueError("Connector received a capability it did not advertise")
    result = (
        execute_read(sessions, settings.household_id, delivery)
        if delivery.tool == NIGHT_READ_TOOL
        else dispatch(delivery)
    )
    body = result.model_dump(mode="json")
    post(
        f"commands/{delivery.command_id}/result",
        ResultSubmission(
            execution_id=delivery.execution_id,
            delivery_attempt=delivery.delivery_attempt,
            lease_token=delivery.lease_token,
            payload_hash=delivery.payload_hash,
            completed_at=utcnow(),
            receipt_id="read_" + digest([delivery.command_id, delivery.payload_hash])[:40],
            result_hash=digest(body),
            business_result=result,
        ),
    )
    return True
