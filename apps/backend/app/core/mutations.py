"""Serialized household writes with durable, actor-scoped idempotency."""

import hashlib
import json
import re
import secrets
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy import select

from app.core.dependencies import CurrentPrincipal, require_origin
from app.core.errors import AppError
from app.core.security import Principal, new_id
from app.db.operations import AuditEntry, Operation
from app.sessions.models import Household


def write_principal(
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    _origin: None = Depends(require_origin),
):
    if not csrf or not csrf.isascii() or not secrets.compare_digest(principal.csrf_token, csrf):
        raise AppError(403, "FORBIDDEN", "CSRF 校验失败")
    return principal


WritePrincipal = Annotated[Principal, Depends(write_principal)]


def operation_key(value: Annotated[str | None, Header(alias="Idempotency-Key")] = None):
    if value is None or re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value) is None:
        raise AppError(400, "VALIDATION_ERROR", "需要有效的 Idempotency-Key")
    return value


OperationKey = Annotated[str, Depends(operation_key)]


def payload_digest(payload) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def operation_identity(principal, key, action) -> str:
    return hashlib.sha256(
        f"{principal.household_id}\0{principal.user_id}\0{action}\0{key}".encode()
    ).hexdigest()


def previous_response(session_factory, principal, key, action, payload):
    """只读查询已有幂等回执，命中则返回上次结果，载荷不同按既有口径冲突。

    有些写操作在落库前必须先调用不可回放的外部能力（例如云端运行时），这类路径
    不能把"是否重放"的判断留给 :func:`mutate`：命中回执时不应再发起外部调用。
    读取本身不加锁、不写库；真正的写入仍由 :func:`mutate` 在同一事务内二次校验，
    所以并发下最多只有一个回执，晚到者仍会拿到先到者的结果。
    """
    digest = payload_digest(payload)
    with session_factory() as db:
        previous = db.get(Operation, operation_identity(principal, key, action))
        if previous is None:
            return None
        if previous.payload_hash != digest:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "相同幂等键对应了不同内容")
        return previous.response


def apply_with_receipt(session_factory, household_id, identity, digest, handler):
    """家庭写事务：同一份锁序、幂等回执与输入版本推进。

    ``handler`` 看到的 ``home.input_version`` 就是本次写入采用的版本；成功提交时统一 +1，
    因此库存、画像、家庭设置和对话回合这些真实变更路径都会推进同一个版本轴。
    """
    with session_factory.begin() as db:
        # Locking writes use READ COMMITTED; readers retain REPEATABLE READ snapshots.
        # This avoids replaying handlers that may also persist local photo files.
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        # One lock order for every writer: household, operation, domain rows.
        home = db.scalar(
            select(Household).where(Household.id == household_id).with_for_update()
        )
        if home is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        previous = db.get(Operation, identity)
        if previous:
            if previous.payload_hash != digest:
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "相同幂等键对应了不同内容")
            return previous.response
        result = handler(db, home)
        db.add(Operation(id=identity, household_id=home.id, payload_hash=digest, response=result))
        home.input_version += 1
        db.flush()
        return result


def mutate(session_factory, principal, key, action, payload, handler):
    return apply_with_receipt(
        session_factory,
        principal.household_id,
        operation_identity(principal, key, action),
        payload_digest(payload),
        handler,
    )


def require_version(current: int, expected: int, resource: str):
    if current != expected:
        raise AppError(
            409,
            "VERSION_CONFLICT",
            "资料已变化，请刷新后重试",
            details={"resource": resource, "current_version": current},
        )


def audit(db, principal, resource, before, after, reason):
    db.add(
        AuditEntry(
            id=new_id("audit"),
            household_id=principal.household_id,
            actor_id=principal.user_id,
            resource=resource,
            before=before,
            after=after,
            reason=reason,
        )
    )
