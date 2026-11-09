from sqlalchemy import select

from app.chat.models import Conversation, Message
from app.chat.schemas import ConversationData, ConversationPage, ConversationSummary, MessageData
from app.core.errors import AppError
from app.core.mutations import audit, mutate, require_version
from app.core.pagination import cursor_scope, decode_page, encode_page
from app.core.security import utcnow


def summary(row):
    return ConversationSummary(
        id=row.route_id,
        backend_thread_id=row.id,
        agent=row.agent,
        title=row.title,
        updated_at=row.updated_at,
        pinned=row.pinned,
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
    if row is None:
        raise AppError(404, "NOT_FOUND", "资源不存在")
    return row


def list_conversations(session_factory, household_id, query):
    scope = cursor_scope(household_id, "chat", [query.agent, query.q])
    after = decode_page(query.cursor, scope)
    with session_factory() as db:
        stmt = select(Conversation).where(Conversation.household_id == household_id)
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
        return ConversationData(
            **summary(row).model_dump(),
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

    return mutate(
        session_factory,
        principal,
        key,
        f"chat.pin:{agent}:{route_id}",
        body.model_dump(mode="json"),
        apply,
    )
