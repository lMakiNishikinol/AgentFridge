import hashlib
import hmac
import uuid
from datetime import timedelta

from fridge_bridge.business import validate_result_binding
from fridge_bridge.contracts import (
    NIGHT_READ_TOOL,
    ClaimInput,
    Delivery,
    GrantRegistration,
    Heartbeat,
    ResultSubmission,
    RevokeInput,
    ToolInput,
    canonical,
    command_hash,
    digest,
    token_hash,
    validate_tool_input,
)
from fridge_bridge.night_transport import NightReadTool, validate_transport_result
from sqlalchemy import func, select

from relay_app.db import now
from relay_app.errors import RelayError
from relay_app.models import (
    Claim,
    Command,
    DeliveryRow,
    Grant,
    Installation,
    Result,
    ResultConflict,
)


def new_id(prefix):
    return f"{prefix}_{uuid.uuid4().hex}"


class RelayService:
    def __init__(self, sessions, settings):
        self.sessions = sessions
        self.settings = settings

    def authenticate(self, bearer, kind):
        if not bearer or not bearer.startswith("Bearer ") or len(bearer) > 512:
            raise RelayError(401, "UNAUTHENTICATED", "A service Bearer credential is required")
        value = token_hash(bearer[7:])
        with self.sessions() as db:
            if kind == "grant":
                row = db.scalar(select(Grant).where(Grant.token_hash == value))
                if row is not None:
                    self._active(db, row)
                    return row.id
            else:
                column = (
                    Installation.connector_hash
                    if kind == "connector"
                    else Installation.coordinator_hash
                )
                row = db.scalar(
                    select(Installation).where(column == value, Installation.enabled.is_(True))
                )
                if row is not None:
                    return row.id
        raise RelayError(401, "UNAUTHENTICATED", "Invalid service credential")

    def _installation(self, db, installation_id):
        row = db.scalar(
            select(Installation).where(Installation.id == installation_id).with_for_update()
        )
        if row is None or not row.enabled:
            raise RelayError(403, "INSTALLATION_DISABLED", "Installation is unavailable")
        return row

    def _active(self, db, grant):
        if grant is None:
            raise RelayError(404, "NOT_FOUND", "Grant not found")
        home = db.get(Installation, grant.installation_id)
        if home is None or not home.enabled:
            raise RelayError(403, "INSTALLATION_DISABLED", "Installation is unavailable")
        if grant.revoked_at is not None:
            raise RelayError(403, "GRANT_REVOKED", "Grant has been revoked")
        if grant.expires_at <= now():
            raise RelayError(403, "GRANT_EXPIRED", "Grant has expired")
        return GrantRegistration.model_validate(grant.registration)

    def register(self, installation_id, registration: GrantRegistration):
        value = registration.model_dump(mode="json")
        with self.sessions.begin() as db:
            self._installation(db, installation_id)
            existing = db.get(Grant, registration.grant_id)
            if existing is not None:
                if (
                    existing.installation_id != installation_id
                    or existing.registration_hash != digest(value)
                ):
                    raise RelayError(
                        409, "IDEMPOTENCY_CONFLICT", "Grant ID already has different content"
                    )
                return {
                    "grant_id": existing.id,
                    "registered": True,
                    "revoked": existing.revoked_at is not None,
                }
            remaining = (registration.expires_at - now()).total_seconds()
            if not 0 < remaining <= self.settings.grant_ttl_max_seconds:
                raise RelayError(
                    422,
                    "GRANT_TTL_INVALID",
                    f"New grants must expire within {self.settings.grant_ttl_max_seconds} seconds",
                )
            if db.scalar(select(Grant.id).where(Grant.token_hash == registration.token_sha256)):
                raise RelayError(
                    409, "CREDENTIAL_REUSED", "Use a distinct credential for each grant"
                )
            db.add(
                Grant(
                    id=registration.grant_id,
                    installation_id=installation_id,
                    token_hash=registration.token_sha256,
                    registration=value,
                    registration_hash=digest(value),
                    expires_at=registration.expires_at,
                )
            )
        return {"grant_id": registration.grant_id, "registered": True, "revoked": False}

    def heartbeat(self, installation_id, heartbeat: Heartbeat):
        with self.sessions.begin() as db:
            row = self._installation(db, installation_id)
            row.capabilities = sorted(set(heartbeat.capabilities))
            row.backend_ready = heartbeat.backend_ready
            row.last_seen = now()
            row.consumer_id = heartbeat.consumer_id
        return {"accepted": True, "bridge_protocol": "0.1"}

    def tools(self, grant_id):
        with self.sessions() as db:
            row = db.get(Grant, grant_id)
            grant = self._active(db, row)
            home = db.get(Installation, row.installation_id)
            if not self._online(home):
                return []
            return sorted(set(grant.allowed_tools).intersection(home.capabilities))

    def _online(self, home):
        return (
            home.backend_ready
            and home.last_seen is not None
            and (now() - home.last_seen).total_seconds() < self.settings.offline_seconds
        )

    def enqueue(self, grant_id, tool, call: ToolInput):
        try:
            validate_tool_input(tool, call)
        except ValueError as exc:
            raise RelayError(422, "TOOL_INPUT_INVALID", str(exc)) from None
        if len(canonical(call.model_dump(mode="json")).encode()) > self.settings.max_request_bytes:
            raise RelayError(413, "INPUT_TOO_LARGE", "Tool input exceeds the JSON limit")
        with self.sessions.begin() as db:
            row = db.get(Grant, grant_id)
            if row is None:
                raise RelayError(404, "NOT_FOUND", "Grant not found")
            home = self._installation(db, row.installation_id)
            grant = self._active(db, row)
            if tool not in grant.allowed_tools:
                raise RelayError(403, "TOOL_FORBIDDEN", "This tool is outside the grant")
            hashed = command_hash(grant, tool, call)
            old = db.scalar(
                select(Command).where(
                    Command.installation_id == home.id, Command.execution_id == call.execution_id
                )
            )
            if old is not None:
                if old.payload_hash != hashed:
                    raise RelayError(
                        409, "EXECUTION_CONFLICT", "Execution ID already has different content"
                    )
                return old.id
            if not self._online(home):
                raise RelayError(
                    503, "BACKEND_OFFLINE", "Phone backend has no recent ready heartbeat"
                )
            if tool not in home.capabilities:
                raise RelayError(503, "TOOL_UNAVAILABLE", "The phone has not implemented this tool")
            self._scope(grant, tool, call.business)
            count = db.scalar(
                select(func.count())
                .select_from(Command)
                .where(
                    Command.installation_id == home.id,
                    Command.delivery_state.in_(["queued", "leased"]),
                    Command.execution_not_after > now(),
                )
            )
            if count >= self.settings.queue_limit:
                raise RelayError(429, "QUEUE_FULL", "Installation queue is full")
            accepted = now()
            command_id = new_id("cmd")
            db.add(
                Command(
                    id=command_id,
                    installation_id=home.id,
                    grant_id=grant_id,
                    execution_id=call.execution_id,
                    tool=tool,
                    call=call.model_dump(mode="json"),
                    payload_hash=hashed,
                    accepted_at=accepted,
                    execution_not_after=min(
                        accepted + timedelta(seconds=self.settings.execution_seconds),
                        grant.expires_at,
                    ),
                    reply_deadline_at=accepted + timedelta(seconds=self.settings.reply_seconds),
                    reconcile_until=accepted + timedelta(seconds=self.settings.reconcile_seconds),
                )
            )
            return command_id

    @staticmethod
    def _scope(grant, tool, args):
        if tool == NIGHT_READ_TOOL:
            value = NightReadTool.model_validate(args)
            if value.read is not None and value.read.context_id != grant.context_id:
                raise RelayError(403, "CONTEXT_MISMATCH", "Read is outside the authorized context")
        if tool == "fridge_proposal_create" and args.get("kind") not in grant.allowed_kinds:
            raise RelayError(403, "PURPOSE_FORBIDDEN", "Proposal kind is outside the grant")
        if (
            tool in {"fridge_proposal_get", "fridge_proposal_validate", "fridge_review_record"}
            and not grant.allow_any_result_ref
            and args.get("result_ref") not in grant.result_refs
        ):
            raise RelayError(403, "REFERENCE_FORBIDDEN", "Proposal reference is outside the grant")
        if tool == "fridge_profile_commit":
            if not grant.allow_any_result_ref and args.get("batch_id") != grant.batch_id:
                raise RelayError(403, "BATCH_FORBIDDEN", "Batch is outside the grant")
            if (
                not grant.allow_any_result_ref
                and args.get("result_ref") not in grant.result_refs
            ):
                raise RelayError(403, "REFERENCE_FORBIDDEN", "Inference is outside the grant")

    def _token(self, delivery):
        key = self.settings.lease_keys.get(delivery.key_id)
        if key is None:
            raise RelayError(
                503, "LEASE_KEY_UNAVAILABLE", "A retained lease verification key is missing"
            )
        payload = canonical(
            {
                "delivery": delivery.id,
                "command": delivery.command_id,
                "claim": delivery.claim_id,
                "consumer": delivery.consumer_id,
                "attempt": delivery.attempt,
                "issued": delivery.issued_at.isoformat(),
                "initial_until": delivery.initial_lease_until.isoformat(),
            }
        )
        return hmac.new(
            key.get_secret_value().encode(), payload.encode(), hashlib.sha256
        ).hexdigest()

    def _delivery(self, db, delivery):
        command = db.get(Command, delivery.command_id)
        grant = GrantRegistration.model_validate(db.get(Grant, command.grant_id).registration)
        return Delivery(
            command_id=command.id,
            execution_id=command.execution_id,
            grant_id=grant.grant_id,
            request_id=grant.request_id,
            task_id=grant.task_id,
            invocation_id=grant.invocation_id,
            context_id=grant.context_id,
            tool=command.tool,
            operation_id=command.call["operation_id"],
            arguments=command.call["business"],
            payload_hash=command.payload_hash,
            delivery_attempt=delivery.attempt,
            lease_token=self._token(delivery),
            accepted_at=command.accepted_at,
            lease_until=delivery.lease_until,
            execution_not_after=command.execution_not_after,
            reply_deadline_at=command.reply_deadline_at,
        )

    def claim_step(self, installation_id, request: ClaimInput):
        """Return (finished, delivery); never wait while a database session is open."""
        claim_id = digest([installation_id, request.claim_id])
        stamp = now()
        with self.sessions.begin() as db:
            home = self._installation(db, installation_id)
            claim = db.get(Claim, claim_id)
            if claim is None:
                claim = Claim(
                    id=claim_id,
                    installation_id=installation_id,
                    consumer_id=request.consumer_id,
                    request_hash=digest(request.model_dump(mode="json")),
                    wait_until=stamp + timedelta(seconds=request.wait_seconds),
                    state="waiting",
                )
                db.add(claim)
                db.flush()
            elif claim.request_hash != digest(request.model_dump(mode="json")):
                raise RelayError(409, "CLAIM_CONFLICT", "Claim ID already has different parameters")
            if claim.state == "none":
                return True, None
            if claim.state == "delivered":
                delivery = db.get(DeliveryRow, claim.delivery_id)
                if (
                    delivery.lease_until <= stamp
                    or db.get(Command, delivery.command_id).attempt != delivery.attempt
                ):
                    raise RelayError(
                        409, "CLAIM_EXPIRED", "The original delivery lease has expired"
                    )
                return True, self._delivery(db, delivery)
            # Expire/revoke queued work; earlier deliveries may have started.
            commands = db.scalars(
                select(Command)
                .where(
                    Command.installation_id == installation_id,
                    Command.delivery_state.in_(["queued", "leased"]),
                )
                .with_for_update(skip_locked=True)
            ).all()
            busy = False
            for command in commands:
                grant = db.get(Grant, command.grant_id)
                if (
                    command.execution_not_after <= stamp
                    or grant.revoked_at is not None
                    or grant.expires_at <= stamp
                ):
                    command.delivery_state = "cancelled" if grant.revoked_at else "expired"
                elif command.delivery_state == "leased":
                    delivery = db.scalar(
                        select(DeliveryRow).where(
                            DeliveryRow.command_id == command.id,
                            DeliveryRow.attempt == command.attempt,
                        )
                    )
                    if delivery.lease_until > stamp:
                        busy = True
                    else:
                        command.delivery_state = "queued"
            candidate = next(
                (
                    c
                    for c in sorted(commands, key=lambda c: c.accepted_at)
                    if c.delivery_state == "queued" and c.tool in home.capabilities
                ),
                None,
            )
            if candidate is not None and not busy and home.backend_ready:
                candidate.attempt += 1
                candidate.delivery_state = "leased"
                candidate.outcome = "unknown"
                until = min(
                    stamp + timedelta(seconds=self.settings.lease_seconds),
                    candidate.execution_not_after,
                )
                delivery = DeliveryRow(
                    id=new_id("delivery"),
                    command_id=candidate.id,
                    claim_id=claim_id,
                    consumer_id=request.consumer_id,
                    attempt=candidate.attempt,
                    key_id=self.settings.current_key_id,
                    issued_at=stamp,
                    initial_lease_until=until,
                    lease_until=until,
                )
                db.add(delivery)
                claim.state = "delivered"
                claim.delivery_id = delivery.id
                db.flush()
                return True, self._delivery(db, delivery)
            if stamp >= claim.wait_until:
                claim.state = "none"
                return True, None
            return False, None

    def _owned(self, db, installation_id, command_id, request):
        self._installation(db, installation_id)
        command = db.get(Command, command_id)
        if (
            command is None
            or command.installation_id != installation_id
            or command.execution_id != request.execution_id
        ):
            raise RelayError(404, "NOT_FOUND", "Command not found")
        delivery = db.scalar(
            select(DeliveryRow).where(
                DeliveryRow.command_id == command_id,
                DeliveryRow.attempt == request.delivery_attempt,
            )
        )
        if (
            delivery is None
            or not request.lease_token.isascii()
            or not hmac.compare_digest(self._token(delivery), request.lease_token)
        ):
            raise RelayError(403, "LEASE_INVALID", "Delivery credential is invalid")
        return command, delivery

    def renew(self, installation_id, command_id, request):
        with self.sessions.begin() as db:
            command, delivery = self._owned(db, installation_id, command_id, request)
            self._active(db, db.get(Grant, command.grant_id))
            stamp = now()
            if (
                command.attempt != delivery.attempt
                or delivery.lease_until <= stamp
                or command.execution_not_after <= stamp
                or command.delivery_state != "leased"
            ):
                raise RelayError(409, "LEASE_EXPIRED", "This delivery can no longer execute")
            delivery.lease_until = min(
                stamp + timedelta(seconds=self.settings.lease_seconds), command.execution_not_after
            )
            return {"lease_until": delivery.lease_until.isoformat(), "stop_requested": False}

    def submit(self, installation_id, command_id, request: ResultSubmission):
        if request.result_hash != digest(request.business_result.model_dump(mode="json")):
            raise RelayError(422, "RESULT_HASH_INVALID", "Result digest does not match")
        if (
            len(canonical(request.model_dump(mode="json")).encode())
            > self.settings.max_result_bytes
        ):
            raise RelayError(413, "RESULT_TOO_LARGE", "Result exceeds the JSON limit")
        conflict = False
        with self.sessions.begin() as db:
            command, delivery = self._owned(db, installation_id, command_id, request)
            grant = db.get(Grant, command.grant_id)
            try:
                validated = validate_transport_result(
                    command.tool,
                    request.business_result.model_dump(mode="json"),
                    request_id=grant.registration["request_id"],
                )
                if command.tool == NIGHT_READ_TOOL:
                    if (
                        validated.ok
                        and validated.data.learning is not None
                        and (validated.data.learning.context_id != grant.registration["context_id"])
                    ):
                        raise ValueError("Learning result context mismatch")
                else:
                    validate_result_binding(
                        command.tool,
                        ToolInput.model_validate(command.call),
                        validated,
                        context_id=grant.registration["context_id"],
                    )
            except ValueError:
                raise RelayError(422, "TOOL_RESULT_INVALID", "Invalid business result") from None
            if (
                command.payload_hash != request.payload_hash
                or request.business_result.request_id != grant.registration["request_id"]
            ):
                raise RelayError(409, "CORRELATION_CONFLICT", "Result does not match the command")
            old = db.get(Result, command.id)
            if old is not None:
                if old.result_hash != request.result_hash or old.receipt_id != request.receipt_id:
                    db.add(
                        ResultConflict(
                            id=new_id("conflict"),
                            command_id=command.id,
                            expected_hash=old.result_hash,
                            received_hash=request.result_hash,
                            created_at=now(),
                        )
                    )
                    conflict = True
                result = old
            else:
                stamp = now()
                if stamp > command.reconcile_until:
                    raise RelayError(
                        410, "RECONCILIATION_EXPIRED", "The relay reconciliation window has ended"
                    )
                if request.completed_at < command.accepted_at - timedelta(
                    seconds=5
                ) or request.completed_at > stamp + timedelta(seconds=5):
                    raise RelayError(
                        422, "CLOCK_SKEW", "Result timestamp is outside the accepted clock window"
                    )
                active = (
                    command.attempt == delivery.attempt
                    and delivery.lease_until > stamp
                    and command.execution_not_after > stamp
                    and command.reply_deadline_at > stamp
                    and grant.revoked_at is None
                    and grant.expires_at > stamp
                    and command.waiter_state == "waiting"
                )
                result = Result(
                    command_id=command.id,
                    receipt_id=request.receipt_id,
                    result_hash=request.result_hash,
                    business_result=request.business_result.model_dump(mode="json"),
                    completed_at=request.completed_at,
                    received_at=stamp,
                    mode="active" if active else "reconciliation_only",
                )
                db.add(result)
                command.delivery_state = "settled"
                command.outcome = "succeeded" if request.business_result.ok else "failed"
            response = {
                "stored": True,
                "command_id": command.id,
                "result_hash": result.result_hash,
                "mode": result.mode,
            }
        if conflict:
            raise RelayError(
                409,
                "RESULT_CONFLICT",
                "A different immutable result already exists; reconcile manually",
            )
        return response

    def revoke(self, installation_id, grant_id, request: RevokeInput):
        with self.sessions.begin() as db:
            self._installation(db, installation_id)
            grant = db.get(Grant, grant_id)
            if grant is None or grant.installation_id != installation_id:
                raise RelayError(404, "NOT_FOUND", "Grant not found")
            hashed = digest(request.model_dump(mode="json"))
            if grant.revoked_at is not None and grant.revoke_hash != hashed:
                raise RelayError(409, "REVOKE_CONFLICT", "Revocation already has different content")
            grant.revoked_at = grant.revoked_at or now()
            grant.revoke_hash = hashed
            return {"grant_id": grant_id, "revoked": True}

    def status(self, installation_id, execution_id, *, grant_id=None):
        with self.sessions.begin() as db:
            self._installation(db, installation_id)
            row = db.scalar(
                select(Command).where(
                    Command.installation_id == installation_id, Command.execution_id == execution_id
                )
            )
            if row is None or (grant_id is not None and row.grant_id != grant_id):
                raise RelayError(404, "NOT_FOUND", "Execution not found")
            result = db.get(Result, row.id)
            if (
                result is None
                and row.execution_not_after <= now()
                and row.delivery_state in {"queued", "leased"}
            ):
                row.delivery_state = "expired"
            return {
                "command_id": row.id,
                "execution_id": row.execution_id,
                "delivery_state": row.delivery_state,
                "outcome": row.outcome,
                "waiter_state": row.waiter_state,
                "delivery_attempt": row.attempt,
                "reply_deadline_at": row.reply_deadline_at.isoformat(),
                "mode": result.mode if result else None,
                "business_result": result.business_result if result else None,
            }

    def grant_status(self, grant_id, execution_id):
        with self.sessions() as db:
            grant = db.get(Grant, grant_id)
            self._active(db, grant)
            installation_id = grant.installation_id
        return self.status(installation_id, execution_id, grant_id=grant_id)

    def finish_wait(self, grant_id, execution_id, delivered):
        with self.sessions.begin() as db:
            grant = db.get(Grant, grant_id)
            self._installation(db, grant.installation_id)
            command = db.scalar(
                select(Command).where(
                    Command.grant_id == grant_id, Command.execution_id == execution_id
                )
            )
            if command is not None:
                command.waiter_state = "delivered" if delivered else "abandoned"

    def request_id(self, grant_id):
        with self.sessions() as db:
            return db.get(Grant, grant_id).registration["request_id"]
