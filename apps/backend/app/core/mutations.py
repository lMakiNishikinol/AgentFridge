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


def mutate(session_factory, principal, key, action, payload, handler):
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    identity = hashlib.sha256(
        f"{principal.household_id}\0{principal.user_id}\0{action}\0{key}".encode()
    ).hexdigest()
    with session_factory.begin() as db:
        # Locking writes use READ COMMITTED; readers retain REPEATABLE READ snapshots.
        # This avoids replaying handlers that may also persist local photo files.
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        # One lock order for every writer: household, operation, domain rows.
        home = db.scalar(
            select(Household).where(Household.id == principal.household_id).with_for_update()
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
        db.flush()
        return result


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
