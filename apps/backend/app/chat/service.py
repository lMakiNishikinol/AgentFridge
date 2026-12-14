"""对话回合：W08 逐轮持久受理、R02 调用登记、补答消费与结果回写。

发送路径是异步受理：受理事务落幂等回执后立即返回 ``queued`` 回执，R02 调用与回写在
后台协程里执行，真实阶段由 ``GET /api/v1/tasks/{task_id}`` 给出。
"""

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from anyio import to_thread
from fridge_bridge.runtime import EntryResponse, PlannerRequest
from sqlalchemy import func, select, update

from app.bridge.models import BridgeProposal
from app.chat.models import ChatFolder, ChatRound, Conversation, Message
from app.chat.schemas import (
    ConversationData,
    ConversationPage,
    ConversationSummary,
    MessageData,
    MessageInput,
    MessageSendData,
)
from app.core.errors import AppError
from app.core.mutations import (
    apply_with_receipt,
    audit,
    operation_identity,
    payload_digest,
    previous_response,
    require_version,
)
from app.core.pagination import cursor_scope, decode_page, encode_page
from app.core.security import new_id, utcnow
from app.db.operations import Operation
from app.integration.ports import CloudRuntimePort
from app.jobs.models import Job, JobInvocation
from app.sessions.models import Household

# 一次 R02 调用的租期：过期后旧代次回执仅供对账。
CALL_LEASE = timedelta(minutes=5)
_TASK_STATES = {"succeeded": "succeeded", "needs_input": "waiting_user", "failed": "failed"}
logger = logging.getLogger("agentfridge.chat")


def _log_task_transition(task_id: str, request_id: str, state: str, error_code: str | None = None):
    logger.info(
        "chat_state_transition",
        extra={
            "task_id": task_id,
            "request_id": request_id,
            "state": state,
            "error_code": error_code,
        },
    )


def _remaining_execution_seconds(deadline: datetime, now: datetime | None = None) -> float:
    return max(0.0, (deadline - (now or utcnow())).total_seconds())


def _is_household_input_conflict(error: AppError) -> bool:
    return (
        error.code == "VERSION_CONFLICT"
        and (error.details or {}).get("resource") == "household_input"
    )


def summary(row):
    return ConversationSummary(
        id=row.route_id,
        backend_thread_id=row.id,
        agent=row.agent,
        title=row.title,
        updated_at=row.updated_at,
        pinned=row.pinned,
        folder_id=row.folder_id,
        archived=row.archived,
        deleted_at=row.deleted_at,
        version=row.version,
        task_id=row.last_task_id,
    )


def find(db, household_id, agent, route_id):
    row = db.scalar(
        select(Conversation).where(
            Conversation.household_id == household_id,
            Conversation.agent == agent,
            Conversation.route_id == route_id,
        )
    )
    if row is None or row.deleted_at is not None:
        raise AppError(404, "NOT_FOUND", "资源不存在")
    return row


def list_conversations(session_factory, household_id, query):
    scope = cursor_scope(household_id, "chat", [query.agent, query.q, query.view])
    after = decode_page(query.cursor, scope)
    with session_factory() as db:
        stmt = select(Conversation).where(Conversation.household_id == household_id)
        if query.view == "active":
            stmt = stmt.where(Conversation.deleted_at.is_(None), Conversation.archived.is_(False))
        elif query.view == "archived":
            stmt = stmt.where(Conversation.deleted_at.is_(None), Conversation.archived.is_(True))
        elif query.view == "trash":
            stmt = stmt.where(Conversation.deleted_at.is_not(None))
        if query.agent:
            stmt = stmt.where(Conversation.agent == query.agent)
        if query.q:
            stmt = stmt.where(Conversation.title.icontains(query.q, autoescape=True))
        if after:
            stmt = stmt.where(Conversation.id > after)
        rows = db.scalars(stmt.order_by(Conversation.id).limit(query.limit + 1)).all()
        return ConversationPage(
            items=[summary(r) for r in rows[: query.limit]],
            next_cursor=encode_page(rows[query.limit - 1].id, scope)
            if len(rows) > query.limit
            else None,
        )


def get_conversation(session_factory, household_id, agent, route_id, query):
    scope = cursor_scope(household_id, "messages", [agent, route_id])
    after = decode_page(query.cursor, scope)
    with session_factory() as db:
        row = find(db, household_id, agent, route_id)
        stmt = select(Message).where(Message.conversation_id == row.id)
        if after:
            prior = db.scalar(
                select(Message.sequence).where(
                    Message.id == after, Message.conversation_id == row.id
                )
            )
            if prior is None:
                raise AppError(422, "VALIDATION_ERROR", "消息 cursor 不属于当前对话")
            stmt = stmt.where(Message.sequence > prior)
        messages = db.scalars(stmt.order_by(Message.sequence).limit(query.limit + 1)).all()
        # 只有通过独立复核的提案才展示：blocked/draft/rejected 一律不能出现在用户窗口。
        visible = set(
            db.scalars(
                select(BridgeProposal.id).where(
                    BridgeProposal.household_id == household_id,
                    BridgeProposal.review_status == "passed",
                )
            ).all()
        )
        return ConversationData(
            **summary(row).model_dump(),
            proposal_refs=list(
                dict.fromkeys(
                    [
                        *[
                            result["result_ref"]
                            for result in db.scalars(
                                select(Job.result)
                                .join(Message, Message.task_id == Job.id)
                                .where(Message.conversation_id == row.id)
                            ).all()
                            if isinstance(result, dict) and result.get("result_ref") in visible
                        ],
                        *[
                            item
                            for item in db.scalars(
                                select(BridgeProposal.id).where(
                                    BridgeProposal.household_id == household_id,
                                    BridgeProposal.context_id.in_(
                                        select(ChatRound.context_id).where(
                                            ChatRound.conversation_id == row.id,
                                            ChatRound.context_id.is_not(None),
                                        )
                                    ),
                                )
                            ).all()
                            if item in visible
                        ],
                    ]
                )
            ),
            waiting_request_id=db.scalar(
                select(ChatRound.request_id).where(
                    ChatRound.conversation_id == row.id, ChatRound.state == "waiting_user"
                )
            ),
            messages=[
                MessageData(id=m.id, role=m.role, content=m.content, created_at=m.created_at)
                for m in messages[: query.limit]
            ],
            next_cursor=encode_page(messages[query.limit - 1].id, scope)
            if len(messages) > query.limit
            else None,
        )


def pin_conversation(session_factory, principal, agent, route_id, body, key):
    def apply(db, home):
        row = find(db, home.id, agent, route_id)
        require_version(row.version, body.expected_version, "conversation")
        before = summary(row).model_dump(mode="json")
        row.pinned = body.pinned
        row.version += 1
        row.updated_at = utcnow()
        after = summary(row).model_dump(mode="json")
        audit(db, principal, f"conversation:{row.id}", before, after, "调整对话置顶")
        return after

    return apply_with_receipt(
        session_factory,
        principal.household_id,
        operation_identity(principal, key, f"chat.pin:{agent}:{route_id}"),
        payload_digest(body.model_dump(mode="json")),
        apply,
    )


def _recent_user_texts(
    session_factory, thread_id: str, exclude_request_id: str, limit: int = 20
) -> list[str]:
    """取该会话最近若干条历史用户原话，不重复包含本轮当前消息。"""
    with session_factory() as db:
        rows = db.scalars(
            select(ChatRound.request_text)
            .where(
                ChatRound.conversation_id == thread_id,
                ChatRound.request_id != exclude_request_id,
            )
            .order_by(ChatRound.created_at.desc())
            .limit(limit)
        ).all()
    return list(reversed(rows))


def build_planner_request(
    *,
    request_id: str,
    task_id: str,
    invocation_id: str,
    checkpoint_id: str,
    route_id: str,
    thread_id: str,
    text: str,
    reply_to_request_id: str | None,
    execution_not_after: datetime,
    reply_deadline_at: datetime,
    history: list[str] | None = None,
) -> PlannerRequest:
    """组装 R02 入参；期限取受理时登记的同一组值，执行期限严格早于回复期限。"""
    return PlannerRequest(
        request_id=request_id,
        task_id=task_id,
        invocation_id=invocation_id,
        context_id=new_id("ctx"),
        execution_not_after=execution_not_after,
        reply_deadline_at=reply_deadline_at,
        agent="main",
        route_id=route_id,
        thread_id=thread_id,
        checkpoint_id=checkpoint_id,
        query=text,
        reply_to_request_id=reply_to_request_id,
        history=history or [],
    )


def assistant_content(response: EntryResponse) -> str:
    """助手消息正文：优先云端回复；失败终态没有回复时记录上游原因，不伪装成功。"""
    if response.reply is not None:
        return response.reply
    if response.error is not None:
        return f"本轮未完成：{response.error.message}"
    return "本轮没有生成回复"


def proposal_of(response: EntryResponse) -> dict | None:
    """原样透传云端结果对象；云端没有给出结果引用时为空。"""
    if response.state != "succeeded" or response.result_ref is None:
        return None
    return response.model_dump(mode="json")


def _next_sequence(db, conversation_id: str) -> int:
    current = db.scalar(
        select(func.max(Message.sequence)).where(Message.conversation_id == conversation_id)
    )
    return 0 if current is None else current + 1


@dataclass(frozen=True)
class RoundContext:
    """受理前的只读事实：会话线程、乐观锁版本与当前等待回合。"""

    conversation_id: str
    thread_id: str
    conversation_version: int
    waiting: ChatRound | None


@dataclass(frozen=True)
class AcceptedRound:
    """受理后要交给云端与回写的事务事实；恢复时沿用同一标识与 checkpoint。"""

    request_id: str
    task_id: str
    thread_id: str
    input_version: int
    invocation_id: str
    checkpoint_id: str
    lease_generation: int
    reply_to_request_id: str | None
    execution_not_after: datetime
    reply_deadline_at: datetime
    text: str
    identity: str
    digest: str


def _round_conflict(message: str, reason: str) -> AppError:
    return AppError(409, "EXECUTION_CONFLICT", message, details={"reason": reason})


def acceptance_receipt(accepted: AcceptedRound) -> MessageSendData:
    """受理回执：只有回合/任务标识与排队态，回复内容交给任务读取端点。"""
    return MessageSendData(
        request_id=accepted.request_id,
        state="queued",
        reply=None,
        missing_fields=[],
        proposal=None,
        task_id=accepted.task_id,
        thread_id=accepted.thread_id,
        input_version=accepted.input_version,
        messages=[],
    )


def writeback_identity(identity: str) -> str:
    """回写事务的幂等身份：回合身份已被受理回执占用，结果另起一条回执去重。"""
    return payload_digest({"round": identity, "phase": "apply"})


def _ensure_conversation(session_factory, principal, agent, route_id, text):
    """首轮消息前建会话；同一 (家庭, agent, 路由) 幂等，已有会话不覆盖标题。"""
    with session_factory.begin() as db:
        existing = db.scalar(
            select(Conversation.id).where(
                Conversation.household_id == principal.household_id,
                Conversation.agent == agent,
                Conversation.route_id == route_id,
            )
        )
        if existing is not None:
            return
        now = utcnow()
        db.add(
            Conversation(
                id=new_id("conv"),
                household_id=principal.household_id,
                route_id=route_id,
                agent=agent,
                title=(text.strip()[:30] or "新对话"),
                version=0,
                created_at=now,
                updated_at=now,
            )
        )


def _load_round(session_factory, household_id, agent, route_id, reply_to_request_id):
    """只读本轮前置事实；补答必须先匹配当前等待回合，匹配不上按契约报错。"""
    with session_factory() as db:
        row = find(db, household_id, agent, route_id)
        waiting = None
        if reply_to_request_id is not None:
            waiting = db.scalar(
                select(ChatRound).where(
                    ChatRound.request_id == reply_to_request_id,
                    ChatRound.household_id == household_id,
                    ChatRound.conversation_id == row.id,
                )
            )
            if waiting is None:
                raise AppError(404, "NOT_FOUND", "等待回合不存在")
            if waiting.state != "waiting_user":
                raise _round_conflict("该等待回合已被消费或已被替换", "CONSUMED")
            if waiting.reply_deadline_at <= utcnow():
                raise _round_conflict("该等待回合已过期", "EXPIRED")
        return RoundContext(
            conversation_id=row.id,
            thread_id=waiting.thread_id if waiting is not None else row.id,
            conversation_version=row.version,
            waiting=waiting,
        )


def _accept_round(
    session_factory,
    principal,
    ctx: RoundContext,
    round_id: str,
    task_id: str,
    invocation_id: str,
    checkpoint_id: str,
    text: str,
    timeout: float,
    digest: str,
    identity: str,
):
    """受理事务：保存会话关联、新任务（或重新排队）、调用登记、回合记录与幂等回执。

    在发起云端调用之前提交，因此进程中断后可按同一回合与 invocation 恢复；同一
    Idempotency-Key 的重复提交命中此处写入的回执，拿到同一回合与任务且不重复执行。
    """
    now = utcnow()
    window = timedelta(seconds=min(timeout, CALL_LEASE.total_seconds() - 1))
    execution_not_after = now + window
    reply_deadline_at = now + window * 2
    with session_factory.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        home = db.scalar(
            select(Household).where(Household.id == principal.household_id).with_for_update()
        )
        if home is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        conv = db.get(Conversation, ctx.conversation_id, with_for_update=True)
        previous = db.scalar(
            select(ChatRound).where(ChatRound.operation_identity == identity).with_for_update()
        )
        if previous is not None:
            if previous.request_digest != digest:
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "相同幂等键对应了不同内容")
            receipt = db.get(Operation, identity)
            if receipt is not None:
                # 并发晚到者：先到者已在同一事务里写入回执，原样返回同一回合与任务。
                return receipt.response
            # 结果未知的重试：同一回合、同一 invocation/checkpoint，只推进租约代次。
            invocation = db.get(JobInvocation, previous.invocation_id, with_for_update=True)
            invocation.lease_generation += 1
            invocation.lease_until = now + CALL_LEASE
            invocation.execution_not_after = execution_not_after
            invocation.reply_deadline_at = reply_deadline_at
            invocation.state = "claimed"
            previous.reply_deadline_at = reply_deadline_at
            task = db.get(Job, previous.task_id, with_for_update=True)
            task.state = "queued"
            task.error = None
            task.attempt += 1
            _log_task_transition(task.id, previous.request_id, "queued")
            return AcceptedRound(
                request_id=previous.request_id,
                task_id=previous.task_id,
                thread_id=previous.thread_id,
                input_version=previous.input_version,
                invocation_id=invocation.id,
                checkpoint_id=invocation.checkpoint_id,
                lease_generation=invocation.lease_generation,
                reply_to_request_id=previous.reply_to_request_id,
                execution_not_after=execution_not_after,
                reply_deadline_at=reply_deadline_at,
                text=previous.request_text,
                identity=identity,
                digest=digest,
            )

        if ctx.waiting is not None:
            waiting = db.get(ChatRound, ctx.waiting.request_id, with_for_update=True)
            if waiting.state != "waiting_user":
                raise _round_conflict("该等待回合已被消费或已被替换", "CONSUMED")
            if waiting.reply_deadline_at <= now:
                raise _round_conflict("该等待回合已过期", "EXPIRED")
            waiting.state = "replied"
            waiting.consumed_at = now
            task_id = waiting.task_id
            thread_id = waiting.thread_id
            task = db.get(Job, task_id, with_for_update=True)
            task.state = "queued"
            task.error = None
            task.attempt += 1
            _log_task_transition(task.id, round_id, "queued")
        else:
            # 新的独立请求替换当前等待回合：用户没有回答就换了话题。
            db.execute(
                update(ChatRound)
                .where(ChatRound.conversation_id == conv.id, ChatRound.state == "waiting_user")
                .values(state="superseded")
            )
            thread_id = conv.id
            db.add(
                Job(
                    id=task_id,
                    household_id=home.id,
                    request_id=round_id,
                    kind="chat",
                    dedupe_key=f"chat:{round_id}",
                    state="queued",
                    attempt=1,
                )
            )
            db.flush()
            _log_task_transition(task_id, round_id, "queued")
        invocation = JobInvocation(
            id=invocation_id,
            household_id=home.id,
            task_id=task_id,
            conversation_id=conv.id,
            request_id=round_id,
            checkpoint_id=checkpoint_id,
            input_version=home.input_version,
            execution_generation=1,
            lease_generation=1,
            lease_until=now + CALL_LEASE,
            execution_not_after=execution_not_after,
            reply_deadline_at=reply_deadline_at,
            request_digest=digest,
            state="claimed",
        )
        db.add(invocation)
        db.flush()
        db.add(
            ChatRound(
                request_id=round_id,
                household_id=home.id,
                conversation_id=conv.id,
                invocation_id=invocation.id,
                task_id=task_id,
                thread_id=thread_id,
                request_text=text,
                reply_to_request_id=ctx.waiting.request_id if ctx.waiting is not None else None,
                request_digest=digest,
                operation_identity=identity,
                input_version=home.input_version,
                conversation_version=conv.version,
                state="queued",
                reply_deadline_at=reply_deadline_at,
            )
        )
        db.flush()
        db.add(
            Message(
                id=new_id("msg"),
                conversation_id=conv.id,
                sequence=_next_sequence(db, conv.id),
                role="user",
                content=text,
                task_id=task_id,
                request_id=round_id,
                created_at=now,
            )
        )
        conv.last_task_id = task_id
        conv.updated_at = now
        conv.version += 1
        accepted = AcceptedRound(
            request_id=round_id,
            task_id=task_id,
            thread_id=thread_id,
            input_version=home.input_version,
            invocation_id=invocation.id,
            checkpoint_id=checkpoint_id,
            lease_generation=1,
            reply_to_request_id=ctx.waiting.request_id if ctx.waiting is not None else None,
            execution_not_after=execution_not_after,
            reply_deadline_at=reply_deadline_at,
            text=text,
            identity=identity,
            digest=digest,
        )
        # 受理即落幂等回执：同键重放返回同一回合与任务，不再触发云端调用。
        db.add(
            Operation(
                id=identity,
                household_id=home.id,
                payload_hash=digest,
                response=acceptance_receipt(accepted).model_dump(mode="json"),
            )
        )
        db.flush()
        return accepted


def _resume_round(
    session_factory, principal, identity: str, digest: str, timeout: float
) -> AcceptedRound | None:
    """同键重放：只有未完成的回合才重新派发，且沿用原 invocation 与 checkpoint。

    已排队且租约仍在的回合说明后台正在执行，重放只读回执、不重复派发；已应用、等待
    补答或被替换的回合同样只读回执。``outcome_unknown`` 或租约过期的回合才推进租约
    代次，使旧代次回执自动失效。
    """
    now = utcnow()
    window = timedelta(seconds=min(timeout, CALL_LEASE.total_seconds() - 1))
    execution_not_after = now + window
    reply_deadline_at = now + window * 2
    with session_factory.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        home = db.scalar(
            select(Household).where(Household.id == principal.household_id).with_for_update()
        )
        if home is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        previous = db.scalar(
            select(ChatRound).where(ChatRound.operation_identity == identity).with_for_update()
        )
        if previous is None or previous.request_digest != digest or previous.state != "queued":
            return None
        invocation = db.get(JobInvocation, previous.invocation_id, with_for_update=True)
        if invocation is None or invocation.state == "applied":
            return None
        if invocation.state == "claimed" and invocation.lease_until > now:
            return None
        invocation.lease_generation += 1
        invocation.lease_until = now + CALL_LEASE
        invocation.execution_not_after = execution_not_after
        invocation.reply_deadline_at = reply_deadline_at
        invocation.state = "claimed"
        previous.reply_deadline_at = reply_deadline_at
        task = db.get(Job, previous.task_id, with_for_update=True)
        task.state = "queued"
        task.error = None
        task.attempt += 1
        _log_task_transition(task.id, previous.request_id, "queued")
        return AcceptedRound(
            request_id=previous.request_id,
            task_id=previous.task_id,
            thread_id=previous.thread_id,
            input_version=previous.input_version,
            invocation_id=invocation.id,
            checkpoint_id=invocation.checkpoint_id,
            lease_generation=invocation.lease_generation,
            reply_to_request_id=previous.reply_to_request_id,
            execution_not_after=execution_not_after,
            reply_deadline_at=reply_deadline_at,
            text=previous.request_text,
            identity=identity,
            digest=digest,
        )


def recover_retryable_conflict(
    session_factory, task_id: str, household_id: str, timeout: float
) -> tuple[AcceptedRound, str] | None:
    """Requeue one persisted input conflict on the original round, invocation and checkpoint."""
    now = utcnow()
    window = timedelta(seconds=min(timeout, CALL_LEASE.total_seconds() - 1))
    execution_not_after = now + window
    reply_deadline_at = now + window * 2
    with session_factory.begin() as db:
        home = db.scalar(select(Household).where(Household.id == household_id).with_for_update())
        task = db.scalar(
            select(Job).where(Job.id == task_id, Job.household_id == household_id).with_for_update()
        )
        if (
            home is None
            or task is None
            or task.kind != "chat"
            or task.state != "retryable"
            or (task.error or {}).get("code") != "VERSION_CONFLICT"
        ):
            return None
        round_ = db.scalar(
            select(ChatRound)
            .where(ChatRound.task_id == task.id, ChatRound.state == "queued")
            .with_for_update()
        )
        invocation = (
            db.get(JobInvocation, round_.invocation_id, with_for_update=True)
            if round_ is not None
            else None
        )
        if (
            invocation is None
            or invocation.state != "outcome_unknown"
            or invocation.execution_generation >= 2
        ):
            return None
        invocation.lease_generation += 1
        invocation.execution_generation += 1
        invocation.input_version = home.input_version
        invocation.lease_until = now + CALL_LEASE
        invocation.execution_not_after = execution_not_after
        invocation.reply_deadline_at = reply_deadline_at
        invocation.state = "claimed"
        round_.input_version = home.input_version
        round_.reply_deadline_at = reply_deadline_at
        task.state = "queued"
        task.error = None
        task.attempt += 1
        task.lease_until = invocation.lease_until
        conv = db.get(Conversation, round_.conversation_id)
        _log_task_transition(task.id, round_.request_id, "queued", "VERSION_CONFLICT_RETRY")
        return (
            AcceptedRound(
                request_id=round_.request_id,
                task_id=task.id,
                thread_id=round_.thread_id,
                input_version=home.input_version,
                invocation_id=invocation.id,
                checkpoint_id=invocation.checkpoint_id,
                lease_generation=invocation.lease_generation,
                reply_to_request_id=round_.reply_to_request_id,
                execution_not_after=execution_not_after,
                reply_deadline_at=reply_deadline_at,
                text=round_.request_text,
                identity=round_.operation_identity,
                digest=round_.request_digest,
            ),
            conv.route_id,
        )


def _bind_context(session_factory, request_id: str, context_id: str) -> str:
    """把本轮 context 绑定到回合；已有绑定则沿用，恢复时不改写。"""
    with session_factory.begin() as db:
        current = db.get(ChatRound, request_id, with_for_update=True)
        if current.context_id is None:
            current.context_id = context_id
        return current.context_id


def _mark_running(session_factory, invocation_id: str, lease_generation: int) -> bool:
    """把当前代次的回合推进到运行态；已非当前调用时返回 False，调用方不再执行。"""
    with session_factory.begin() as db:
        invocation = db.get(JobInvocation, invocation_id, with_for_update=True)
        if (
            invocation is None
            or invocation.state != "claimed"
            or invocation.lease_generation != lease_generation
        ):
            return False
        task = db.get(Job, invocation.task_id, with_for_update=True)
        task.state = "running"
        task.lease_until = invocation.lease_until
        logger.info(
            "chat_state_transition",
            extra={
                "task_id": task.id,
                "request_id": invocation.request_id,
                "state": "running",
                "error_code": None,
            },
        )
        return True


def _refresh_household_input(
    session_factory, household_id: str, accepted: AcceptedRound
) -> AcceptedRound | None:
    """Refresh the same registered round once after its household input version changes."""
    with session_factory.begin() as db:
        home = db.scalar(select(Household).where(Household.id == household_id).with_for_update())
        invocation = db.get(JobInvocation, accepted.invocation_id, with_for_update=True)
        if home is None or invocation is None:
            return None
        round_ = db.get(ChatRound, accepted.request_id, with_for_update=True)
        if (
            invocation.state != "claimed"
            or invocation.lease_generation != accepted.lease_generation
            or invocation.execution_generation >= 2
            or invocation.lease_until <= utcnow()
            or round_ is None
        ):
            return None
        invocation.input_version = home.input_version
        invocation.execution_generation += 1
        round_.input_version = home.input_version
        logger.info(
            "chat_state_transition",
            extra={
                "task_id": accepted.task_id,
                "request_id": accepted.request_id,
                "state": "running",
                "error_code": "VERSION_CONFLICT_RETRY",
            },
        )
        return replace(accepted, input_version=home.input_version)


def _mark_terminal(session_factory, accepted: AcceptedRound, error: AppError):
    """A failed chat invocation is terminal for its task and round; no queued round is stranded."""
    with session_factory.begin() as db:
        invocation = db.get(JobInvocation, accepted.invocation_id, with_for_update=True)
        if (
            invocation is None
            or invocation.state != "claimed"
            or invocation.lease_generation != accepted.lease_generation
        ):
            return
        task = db.get(Job, accepted.task_id, with_for_update=True)
        round_ = db.get(ChatRound, accepted.request_id, with_for_update=True)
        if task is None or round_ is None:
            return
        invocation.state = "outcome_unknown"
        task.state = "failed"
        task.result = None
        task.error = {"code": error.code, "message": error.message, "details": error.details}
        task.lease_until = None
        round_.state = "failed"
        logger.error(
            "chat_state_transition",
            extra={
                "task_id": task.id,
                "request_id": round_.request_id,
                "state": "failed",
                "error_code": error.code,
            },
        )


def _apply_round(db, home, invocation_id: str, lease_generation: int, response: EntryResponse):
    """回写事务：只采纳当前调用与当前代次的结果，并原子推进会话、任务与回合。"""
    now = utcnow()
    invocation = db.get(JobInvocation, invocation_id, with_for_update=True)
    if (
        invocation is None
        or invocation.state != "claimed"
        or invocation.lease_generation != lease_generation
        or invocation.lease_until <= now
    ):
        raise _round_conflict("该调用已失效，结果仅供对账", "STALE_INVOCATION")
    round_ = db.get(ChatRound, invocation.request_id, with_for_update=True)
    require_version(home.input_version, round_.input_version, "household_input")
    conv = db.get(Conversation, round_.conversation_id, with_for_update=True)
    # Metadata edits (pin, folder, archive) do not invalidate an accepted reply.
    # The household input version and invocation lease above still bind its input.

    sequence = _next_sequence(db, conv.id)
    user_message = db.scalar(
        select(Message).where(
            Message.conversation_id == conv.id,
            Message.request_id == round_.request_id,
            Message.role == "user",
        )
    )
    if user_message is None:
        user_message = Message(
            id=new_id("msg"),
            conversation_id=conv.id,
            sequence=sequence,
            role="user",
            content=round_.request_text,
            task_id=round_.task_id,
            request_id=round_.request_id,
            created_at=round_.created_at,
        )
        db.add(user_message)
        sequence += 1
    assistant_message = Message(
        id=new_id("msg"),
        conversation_id=conv.id,
        sequence=sequence,
        role="assistant",
        content=assistant_content(response),
        task_id=round_.task_id,
        request_id=round_.request_id,
        created_at=now,
    )
    db.add(assistant_message)
    rows = [user_message, assistant_message]
    conv.last_task_id = round_.task_id
    conv.updated_at = now
    conv.version += 1

    task = db.get(Job, round_.task_id, with_for_update=True)
    task.state = _TASK_STATES[response.state]
    task.result = {
        "reply": assistant_content(response),
        "domain": response.domain,
        "stage": response.stage,
        "result_ref": response.result_ref,
        "review_status": response.review_status,
        "missing_fields": list(response.missing_fields),
    }
    logger.info(
        "chat_state_transition",
        extra={
            "task_id": task.id,
            "request_id": round_.request_id,
            "state": task.state,
            "error_code": task.error.get("code") if task.error else None,
        },
    )
    round_.state = "waiting_user" if response.state == "needs_input" else "applied"
    invocation.state = "applied"
    invocation.response = response.model_dump(mode="json")
    invocation.result_digest = payload_digest(invocation.response)
    invocation.applied_at = now

    return MessageSendData(
        request_id=round_.request_id,
        state=response.state,
        reply=response.reply,
        missing_fields=list(response.missing_fields),
        proposal=proposal_of(response),
        task_id=round_.task_id,
        thread_id=round_.thread_id,
        input_version=round_.input_version,
        messages=[
            MessageData(id=item.id, role=item.role, content=item.content, created_at=now)
            for item in rows
        ],
    ).model_dump(mode="json")


async def send_message(
    session_factory,
    principal,
    agent,
    route_id,
    body: MessageInput,
    key,
    runtime: CloudRuntimePort,
    timeout: float,
    notifier=None,
    schedule=None,
) -> MessageSendData:
    """用户发一条消息：受理回合、落幂等回执后立即返回 ``queued`` 回执。

    R02 调用与回写交给 ``schedule`` 调度的后台协程（:func:`run_round`），真实阶段由
    ``GET /api/v1/tasks/{task_id}`` 给出。重复提交同一 Idempotency-Key 命中受理回执，
    不会重复调用云端或重复落库；只有"结果未知"（任务 ``retryable``）的回合按既有语义
    沿用原 invocation/checkpoint 重新派发。补答只消费当前等待回合并沿用原 task/thread，
    本回合使用新的 request_id。
    """
    action = f"chat.message:{agent}:{route_id}"
    payload = body.model_dump(mode="json")
    digest = payload_digest(payload)
    identity = operation_identity(principal, key, action)
    replayed = await to_thread.run_sync(
        previous_response, session_factory, principal, key, action, payload
    )
    if replayed is not None:
        accepted = await to_thread.run_sync(
            _resume_round, session_factory, principal, identity, digest, timeout
        )
        if accepted is None:
            # 回合已结束或在执行中：原样返回受理回执，不重复派发。
            return MessageSendData.model_validate(replayed)
    else:
        await to_thread.run_sync(
            _ensure_conversation, session_factory, principal, agent, route_id, body.text
        )
        ctx = await to_thread.run_sync(
            _load_round,
            session_factory,
            principal.household_id,
            agent,
            route_id,
            body.reply_to_request_id,
        )
        accepted = await to_thread.run_sync(
            _accept_round,
            session_factory,
            principal,
            ctx,
            new_id("req"),
            ctx.waiting.task_id if ctx.waiting is not None else new_id("task"),
            new_id("inv"),
            new_id("ckpt"),
            body.text,
            timeout,
            digest,
            identity,
        )
        if isinstance(accepted, dict):
            # 并发晚到者：先到者已受理，回执即结果，不重复派发。
            return MessageSendData.model_validate(accepted)

    if notifier is not None:
        notifier.notify()
    if schedule is not None:
        schedule(
            run_round,
            session_factory,
            principal.household_id,
            runtime,
            accepted,
            route_id,
            notifier,
        )
    return acceptance_receipt(accepted)


def _apply_result(
    session_factory, household_id: str, accepted: AcceptedRound, response: EntryResponse
):
    """回写事务：受理回执已占用回合身份，结果按独立回写身份幂等，重复执行只读原结果。"""
    return apply_with_receipt(
        session_factory,
        household_id,
        writeback_identity(accepted.identity),
        accepted.digest,
        lambda db, home: _apply_round(
            db, home, accepted.invocation_id, accepted.lease_generation, response
        ),
    )


def _notify(notifier):
    """后台协程里唤醒状态流：没有已连接流是常态，唤醒失败只记录不抛出。"""
    if notifier is None:
        return
    try:
        notifier.notify()
    except RuntimeError:
        logger.warning("sse_notify_failed", extra={"source": "chat.round"})


async def run_round(
    session_factory,
    household_id: str,
    runtime: CloudRuntimePort,
    accepted: AcceptedRound,
    route_id: str,
    notifier=None,
):
    """后台执行一条已受理回合：运行态 → context 绑定 → R02 → 单事务回写。

    只使用 app 级依赖与受理时构造好的数据，不持有请求对象 ``Request``；任何异常（包括
    非 AppError）都落到 Job，绝不抛回响应之后的处理链。
    """
    try:
        current = await to_thread.run_sync(
            _mark_running, session_factory, accepted.invocation_id, accepted.lease_generation
        )
        if not current:
            # 该调用已不是当前代次（被替换或已应用）：后台重复执行只做检测，不写任何东西。
            return
        history = await to_thread.run_sync(
            _recent_user_texts,
            session_factory,
            accepted.thread_id,
            accepted.request_id,
        )
        planner = build_planner_request(
            request_id=accepted.request_id,
            task_id=accepted.task_id,
            invocation_id=accepted.invocation_id,
            checkpoint_id=accepted.checkpoint_id,
            route_id=route_id,
            thread_id=accepted.thread_id,
            text=accepted.text,
            reply_to_request_id=accepted.reply_to_request_id,
            execution_not_after=accepted.execution_not_after,
            reply_deadline_at=accepted.reply_deadline_at,
            history=history,
        )
        planner = planner.model_copy(
            update={
                "context_id": await to_thread.run_sync(
                    _bind_context, session_factory, accepted.request_id, planner.context_id
                )
            }
        )
        remaining = _remaining_execution_seconds(accepted.execution_not_after)
        async with asyncio.timeout(remaining):
            response = await runtime.plan(
                planner, household_id=household_id, input_version=accepted.input_version
            )
            try:
                await to_thread.run_sync(
                    _apply_result, session_factory, household_id, accepted, response
                )
            except AppError as error:
                if not _is_household_input_conflict(error):
                    raise
                refreshed = await to_thread.run_sync(
                    _refresh_household_input, session_factory, household_id, accepted
                )
                if refreshed is None:
                    raise AppError(
                        409,
                        "VERSION_CONFLICT",
                        "家庭输入在本轮重试期间再次变化，任务已结束",
                        details={"resource": "household_input"},
                    ) from error
                accepted = refreshed
                response = await runtime.plan(
                    planner, household_id=household_id, input_version=accepted.input_version
                )
                await to_thread.run_sync(
                    _apply_result, session_factory, household_id, accepted, response
                )
    except TimeoutError:
        await to_thread.run_sync(
            _mark_terminal,
            session_factory,
            accepted,
            AppError(503, "UPSTREAM_TIMEOUT", "云端运行时超过任务执行期限"),
        )
    except AppError as error:
        await to_thread.run_sync(_mark_terminal, session_factory, accepted, error)
    except Exception as error:  # noqa: BLE001 - 未预期异常同样要落到 Job，不能丢在后台
        logger.error(
            "chat_round_failed",
            extra={
                "request_id": accepted.request_id,
                "task_id": accepted.task_id,
                "state": "failed",
                "error_code": "INTERNAL_ERROR",
                "exception_type": type(error).__name__,
            },
        )
        await to_thread.run_sync(
            _mark_terminal,
            session_factory,
            accepted,
            AppError(500, "INTERNAL_ERROR", "服务暂时无法处理请求"),
        )
    finally:
        _notify(notifier)


def apply_runtime_result(session_factory, lease_generation: int, input_version: int, response):
    """agent → backend 回传：云端结果写回已登记的当前调用并推进任务状态。

    已应用的相同回执原样返回；同一逻辑调用的不同结果按契约冲突；旧代次或过期结果
    只返回对账冲突，不重放写入。
    """
    with session_factory() as db:
        invocation = db.get(JobInvocation, response.invocation_id)
        if invocation is None:
            raise AppError(404, "NOT_FOUND", "调用未登记")
        round_ = db.get(ChatRound, invocation.request_id)
        if round_ is None:
            raise AppError(404, "NOT_FOUND", "该调用不属于对话回合")
        if (response.request_id, response.task_id) != (round_.request_id, round_.task_id):
            raise _round_conflict("回执与已登记调用不一致", "BINDING_MISMATCH")
        if invocation.state == "applied":
            if invocation.result_digest != payload_digest(response.model_dump(mode="json")):
                raise AppError(409, "RESULT_CONFLICT", "同一调用登记了不同结果")
        elif invocation.lease_generation != lease_generation:
            raise _round_conflict("租约代次已变化，结果仅供对账", "STALE_GENERATION")
        elif invocation.lease_until <= utcnow():
            raise _round_conflict("调用已过期，结果仅供对账", "LEASE_EXPIRED")
        elif invocation.input_version != input_version:
            raise AppError(
                409,
                "VERSION_CONFLICT",
                "回执输入版本与登记不一致",
                details={
                    "resource": "household_input",
                    "current_version": invocation.input_version,
                },
            )
        household_id = round_.household_id
        # 回合身份已被受理回执占用，回传结果按独立回写身份去重。
        identity = writeback_identity(round_.operation_identity)
        request_digest = round_.request_digest

    def handler(db, home):
        return _apply_round(db, home, response.invocation_id, lease_generation, response)

    return MessageSendData.model_validate(
        apply_with_receipt(session_factory, household_id, identity, request_digest, handler)
    )


def lookup_invocation(session_factory, invocation_id: str) -> dict:
    """未知写入对账：只按已登记的 invocation 判定，未登记即确认未开始。"""
    with session_factory() as db:
        row = db.get(JobInvocation, invocation_id)
        if row is None:
            return {"state": "not_started"}
        if row.state == "applied":
            return {"state": "applied", "result": row.response}
        if row.state == "claimed" and row.lease_until > utcnow():
            return {"state": "in_flight"}
        return {"state": "not_started"}


def change_conversation(session_factory, principal, agent, route_id, body, key):
    def apply(db, home):
        row = db.scalar(
            select(Conversation).where(
                Conversation.household_id == home.id,
                Conversation.agent == agent,
                Conversation.route_id == route_id,
            )
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "对话不存在")
        require_version(row.version, body.expected_version, "conversation")
        before = summary(row).model_dump(mode="json")
        if body.action == "restore":
            row.deleted_at = None
        elif row.deleted_at is not None:
            raise AppError(409, "INVALID_STATE", "请先恢复对话")
        elif body.action == "delete":
            row.deleted_at = utcnow()
        elif body.action in {"archive", "unarchive"}:
            row.archived = body.action == "archive"
        elif body.action == "move":
            folder = db.get(ChatFolder, body.folder_id) if body.folder_id else None
            if body.folder_id and (folder is None or folder.household_id != home.id):
                raise AppError(404, "NOT_FOUND", "文件夹不存在")
            row.folder_id = body.folder_id
        row.version += 1
        after = summary(row).model_dump(mode="json")
        audit(db, principal, f"conversation:{row.id}", before, after, body.action)
        return after

    return apply_with_receipt(
        session_factory,
        principal.household_id,
        operation_identity(principal, key, f"chat.manage:{agent}:{route_id}"),
        payload_digest(body.model_dump(mode="json")),
        apply,
    )


def folders(session_factory, household_id):
    with session_factory() as db:
        return [
            {"id": r.id, "name": r.name}
            for r in db.scalars(
                select(ChatFolder)
                .where(ChatFolder.household_id == household_id)
                .order_by(ChatFolder.name)
            )
        ]


def change_folder(session_factory, principal, folder_id, name, key):
    def apply(db, home):
        row = db.get(ChatFolder, folder_id) if folder_id else None
        if folder_id and (row is None or row.household_id != home.id):
            raise AppError(404, "NOT_FOUND", "文件夹不存在")
        before = {"id": row.id, "name": row.name} if row else None
        if name is None:
            db.execute(
                update(Conversation)
                .where(Conversation.folder_id == row.id)
                .values(folder_id=None, version=Conversation.version + 1)
            )
            db.delete(row)
            result = {"id": folder_id, "deleted": True}
        else:
            if row is None:
                row = ChatFolder(id=new_id("folder"), household_id=home.id, name=name)
                db.add(row)
            else:
                row.name = name
            result = {"id": row.id, "name": row.name}
        audit(db, principal, f"chat.folder:{result['id']}", before, result, "管理聊天文件夹")
        return result

    return apply_with_receipt(
        session_factory,
        principal.household_id,
        operation_identity(principal, key, f"chat.folder:{folder_id or 'new'}"),
        payload_digest({"folder_id": folder_id, "name": name}),
        apply,
    )
