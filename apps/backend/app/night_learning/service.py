"""Database authority for night-learning-1. Models and remote calls stay outside transactions."""

from datetime import timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fridge_bridge.contracts import digest
from fridge_bridge.night_learning import (
    Event,
    EvidenceChange,
    FrozenNightWorkset,
    LearningRead,
    LearningReadResult,
    LearningView,
    MealLearningScope,
    MealRecord,
    NightConsumption,
    NightLearningCommit,
    NightLearningComputation,
    NightLearningReceipt,
    RecordRef,
    scope_matches,
    season_of,
)
from sqlalchemy import func, select

from app.core.errors import AppError
from app.core.security import new_id, utcnow
from app.db.transactions import run_transaction
from app.night_learning.models import (
    NightEvidenceRevision,
    NightLearningBatch,
    NightLearningOperation,
    NightLearningState,
    NightPlanningContext,
)
from app.recipes.models import Intake
from app.sessions.models import Household

SHANGHAI = ZoneInfo("Asia/Shanghai")


def conflict(message: str) -> AppError:
    return AppError(409, "VERSION_CONFLICT", message)


def forbidden() -> AppError:
    return AppError(403, "FORBIDDEN", "夜间学习资料未授权")


def lock_household(db, household_id: str):
    row = db.scalar(select(Household).where(Household.id == household_id).with_for_update())
    if row is None:
        raise forbidden()
    return row


def learning_state(db, household_id: str):
    state = db.get(NightLearningState, household_id)
    if state is None:
        state = NightLearningState(
            household_id=household_id,
            source_cursor=0,
            consumed_cursor=0,
            learning_version=0,
            view=LearningView().model_dump(mode="json"),
            reviewed=[],
            withdrawals={},
        )
        db.add(state)
        db.flush()
    return state


def append_change(db, state: NightLearningState, change: EvidenceChange):
    """The caller owns the household lock used by every evidence writer."""
    state.source_cursor += 1
    db.add(
        NightEvidenceRevision(
            household_id=state.household_id,
            cursor=state.source_cursor,
            record_id=change.source.record_id,
            revision=change.source.revision,
            record=change.record.model_dump(mode="json") if change.record else None,
        )
    )


def revisions(db, household_id, cursor=None):
    evidence = NightEvidenceRevision
    latest = select(func.max(evidence.cursor)).where(evidence.household_id == household_id)
    if cursor is not None:
        latest = latest.where(evidence.cursor <= cursor)
    latest = latest.group_by(evidence.record_id)
    query = select(evidence).where(
        evidence.household_id == household_id, evidence.cursor.in_(latest)
    )
    return {
        row.record_id: EvidenceChange.model_validate(
            {
                "source": {"record_id": row.record_id, "revision": row.revision},
                "record": row.record,
            }
        )
        for row in db.scalars(query)
    }


def legacy_intake_change(row: Intake) -> EvidenceChange:
    ref = RecordRef(record_id=f"i_{digest(row.id)[:40]}", revision=row.version)
    record = None
    if row.deleted_at is None:
        record = MealRecord(
            source=ref,
            occasion_id=ref.record_id,
            kind="eaten",
            setting="outside" if row.origin == "outside" else "home",
            occurred_on=row.consumed_on,
            reported_at=row.created_at,
        )
    return EvidenceChange(source=ref, record=record)


def project_legacy_intake(db, home, row):
    """An intake proves a date. Its synthetic handle cannot support a preference."""
    change = legacy_intake_change(row)
    append_change(db, learning_state(db, home.id), change)


def sync_legacy(db, state):
    current = revisions(db, state.household_id)
    rows = db.scalars(select(Intake).where(Intake.household_id == state.household_id))
    for row in rows:
        change = legacy_intake_change(row)
        old = current.get(change.source.record_id)
        if old is None or old.source.revision < change.source.revision:
            append_change(db, state, change)


def active_event_refs(current, day):
    return tuple(
        sorted(
            {
                item.record.scope.ref
                for item in current.values()
                if item.record is not None
                and isinstance(item.record.scope, Event)
                and item.record.scope.start_on <= day < item.record.scope.end_before
            },
            key=lambda ref: (ref.record_id, ref.revision),
        )
    )


def freeze_workset(sessions, household_id, *, clock=utcnow):
    def freeze(db):
        home = lock_household(db, household_id)
        state = learning_state(db, home.id)
        now = clock()
        as_of = now.astimezone(SHANGHAI).date()
        sync_legacy(db, state)
        db.flush()
        if state.source_cursor == state.consumed_cursor and state.projected_on == as_of:
            return None
        prior_batch = db.scalar(
            select(NightLearningBatch)
            .where(
                NightLearningBatch.household_id == home.id,
                NightLearningBatch.expires_at > now,
            )
            .order_by(NightLearningBatch.expires_at.desc())
            .limit(1)
        )
        if prior_batch is not None:
            frozen = FrozenNightWorkset.model_validate(prior_batch.snapshot)
            if (
                frozen.cursor_from == state.consumed_cursor
                and frozen.cursor_to == state.source_cursor
                and frozen.profile_version == home.profile_version
                and frozen.learning_version == state.learning_version
                and frozen.as_of == as_of
            ):
                return frozen
        previous = revisions(db, home.id, state.consumed_cursor)
        latest = revisions(db, home.id, state.source_cursor)
        workset = FrozenNightWorkset(
            batch_id=new_id("nb"),
            snapshot_ref=new_id("ns"),
            household_id=home.id,
            cursor_from=state.consumed_cursor,
            cursor_to=state.source_cursor,
            profile_version=home.profile_version,
            learning_version=state.learning_version,
            expires_at=now + timedelta(minutes=15),
            as_of=as_of,
            current=tuple(previous.values()),
            changes=tuple(item for key, item in latest.items() if item != previous.get(key)),
            reviewed=state.reviewed,
            previous=state.view,
            events=active_event_refs(latest, as_of),
        )
        db.add(
            NightLearningBatch(
                id=workset.batch_id,
                household_id=home.id,
                snapshot_ref=workset.snapshot_ref,
                snapshot=workset.model_dump(mode="json"),
                expires_at=workset.expires_at,
            )
        )
        return workset

    return run_transaction(sessions, freeze)


def _batch(db, home, batch_id, clock):
    row = db.get(NightLearningBatch, batch_id)
    if row is None or row.household_id != home.id:
        raise forbidden()
    if row.expires_at <= clock():
        raise conflict("夜间批次已过期")
    return row


def _check_frozen(home, state, frozen):
    if (
        home.profile_version != frozen.profile_version
        or state.learning_version != frozen.learning_version
        or state.consumed_cursor != frozen.cursor_from
        or state.source_cursor != frozen.cursor_to
    ):
        raise conflict("夜间证据、画像或读视图已变化")


def record_computation(
    sessions, household_id, batch_id, result: NightLearningComputation, *, clock=utcnow
):
    def store(db):
        home = lock_household(db, household_id)
        state = learning_state(db, home.id)
        batch = _batch(db, home, batch_id, clock)
        frozen = FrozenNightWorkset.model_validate(batch.snapshot)
        _check_frozen(home, state, frozen)
        if result.snapshot_ref != frozen.snapshot_ref:
            raise forbidden()
        latest = {item.source.record_id: item for item in (*frozen.current, *frozen.changes)}
        valid = {item.source for item in latest.values() if item.record is not None}
        if any(item.source not in valid for item in result.reviewed):
            raise forbidden()
        delta = result.delta
        if delta is not None:
            allowed = {item.candidate_id for item in frozen.previous.candidates}
            upsert_ids = {item.candidate_id for item in delta.upserts}
            if (
                set(delta.retire_ids).difference(allowed)
                or upsert_ids.intersection(delta.retire_ids)
                or len(upsert_ids) != len(delta.upserts)
                or any(set(item.support).difference(valid) for item in delta.upserts)
            ):
                raise forbidden()
        command = NightLearningCommit(
            operation_id=f"op_{digest([batch.id, batch.snapshot_ref])[:40]}",
            batch_id=batch.id,
            snapshot_ref=batch.snapshot_ref,
            expected_profile_version=frozen.profile_version,
            expected_learning_version=frozen.learning_version,
            delta=delta,
        )
        body = command.model_dump(mode="json")
        reviewed = [item.model_dump(mode="json") for item in result.reviewed]
        if batch.command is not None and (
            batch.command != body or batch.reviewed_result != reviewed
        ):
            raise conflict("同批次计算结果与已登记内容不一致")
        batch.command, batch.reviewed_result = body, reviewed
        return command

    return run_transaction(sessions, store)


def _operation(db, household_id, operation_id, request_hash):
    row = db.get(NightLearningOperation, operation_id)
    if row is None:
        return None
    if row.household_id != household_id:
        raise forbidden()
    if row.request_hash != request_hash:
        raise AppError(409, "IDEMPOTENCY_CONFLICT", "操作标识已绑定另一请求")
    return NightLearningReceipt.model_validate(row.receipt)


def reconcile(sessions, household_id, operation_id, request_hash):
    with sessions() as db:
        return _operation(db, household_id, operation_id, request_hash)


def commit(sessions, household_id, command: NightLearningCommit, *, clock=utcnow):
    def write(db):
        home = lock_household(db, household_id)
        request_hash = command.request_digest()
        old = _operation(db, home.id, command.operation_id, request_hash)
        if old is not None:
            return old.verify(command)
        batch = _batch(db, home, command.batch_id, clock)
        if batch.command != command.model_dump(mode="json") or batch.reviewed_result is None:
            raise forbidden()
        state = learning_state(db, home.id)
        frozen = FrozenNightWorkset.model_validate(batch.snapshot)
        _check_frozen(home, state, frozen)
        view = LearningView.model_validate(state.view)
        delta = command.delta
        retired_ids = ()
        if delta is not None:
            retired_ids = delta.retire_ids
            candidates = {item.candidate_id: item for item in view.candidates}
            for key in retired_ids:
                candidates.pop(key, None)
            candidates.update((item.candidate_id, item) for item in delta.upserts)
            view = LearningView(
                candidates=tuple(candidates[key] for key in sorted(candidates)),
                effective_dates=view.effective_dates
                if delta.effective_dates is None
                else delta.effective_dates,
                preparation_count=view.preparation_count
                if delta.preparation_count is None
                else delta.preparation_count,
            )
            state.learning_version += 1
            state.view = view.model_dump(mode="json")
        state.consumed_cursor = frozen.cursor_to
        state.projected_on = frozen.as_of
        state.reviewed = batch.reviewed_result
        receipt = NightLearningReceipt(
            operation_id=command.operation_id,
            batch_id=command.batch_id,
            outcome="changed" if delta is not None else "no_change",
            profile_version=home.profile_version,
            learning_version=state.learning_version,
            retired_ids=retired_ids,
            effective_dates=view.effective_dates,
            effective_day_count=len(view.effective_dates),
        ).verify(command)
        db.add(
            NightLearningOperation(
                id=command.operation_id,
                household_id=home.id,
                batch_id=batch.id,
                request_hash=request_hash,
                receipt=receipt.model_dump(mode="json"),
            )
        )
        return receipt

    return run_transaction(sessions, write)


def register_planning_context(
    sessions,
    *,
    household_id,
    task_id,
    principal_id,
    context_id,
    scope: MealLearningScope,
    expires_at,
    taste_conflict=False,
    modification=None,
    modification_matters=False,
    event_scope: Event | None = None,
):
    """Call from the trusted task coordinator after validating the confirmed user choice."""

    # 可信入口必须交出已认证主体。缺少 principal 时按未授权拒绝，不写匿名登记：
    # 否则 principal_id 会以空值进入非空列，只能由数据库抛错退化成 500。
    if not principal_id or not str(principal_id).strip():
        raise forbidden()

    def write(db):
        lock_household(db, household_id)
        row = db.get(NightPlanningContext, context_id)
        if row is None:
            row = NightPlanningContext(
                id=context_id,
                household_id=household_id,
                task_id=task_id,
                principal_id=principal_id,
            )
            db.add(row)
        elif (row.household_id, row.task_id, row.principal_id) != (
            household_id,
            task_id,
            principal_id,
        ):
            raise forbidden()
        if event_scope is not None and (
            event_scope.ref != scope.event
            or not (event_scope.start_on <= scope.planned_on < event_scope.end_before)
        ):
            raise conflict("已确认临时事件与本餐日期不一致")
        row.scope = scope.model_dump(mode="json")
        row.evidence_context = {
            "taste_conflict": taste_conflict,
            "modification": modification.model_dump(mode="json") if modification else None,
            "modification_matters": modification_matters,
            "event_scope": event_scope.model_dump(mode="json") if event_scope else None,
        }
        row.expires_at = expires_at

    run_transaction(sessions, write)


def _context(db, household_id, task_id, principal_id, context_id, now):
    row = db.get(NightPlanningContext, context_id)
    if (
        row is None
        or (row.household_id, row.task_id, row.principal_id)
        != (household_id, task_id, principal_id)
        or row.expires_at <= now
    ):
        raise forbidden()
    return row


def planning_scope(sessions, household_id, task_id, principal_id, context_id, *, clock=utcnow):
    with sessions() as db:
        row = _context(db, household_id, task_id, principal_id, context_id, clock())
        return MealLearningScope.model_validate(row.scope)


def _available(db, state, view, request, role, day):
    latest = revisions(db, state.household_id)
    valid_refs = {item.source for item in latest.values() if item.record is not None}
    invalid = set(state.withdrawals)
    candidates = []
    for item in view.candidates:
        if set(item.support).difference(valid_refs) or (
            isinstance(item.scope, Event) and item.scope.end_before <= day
        ):
            invalid.add(item.candidate_id)
        if item.candidate_id in invalid:
            continue
        if role == "health" or (
            item.state == "active"
            and (item.subject_id is None or item.subject_id == request.subject_id)
            and scope_matches(item.scope, request.planned_on, event=request.event)
            and (item.season_cycle is None or item.season_cycle == season_of(request.planned_on)[1])
        ):
            candidates.append(item)
    # Immediate date withdrawals do not wait for model calls.
    reviewed = {
        (item["source"]["record_id"], item["source"]["revision"]) for item in state.reviewed
    }
    effective = set()
    for item in latest.values():
        row = item.record
        if row is None or row.occurred_on is None or row.occurred_on > day:
            continue
        if row.kind in {"prepared", "eaten"} or (
            row.kind == "evaluation"
            and not (isinstance(row.scope, Event) and row.scope.end_before <= day)
            and (row.structured or (row.source.record_id, row.source.revision) in reviewed)
        ):
            effective.add(row.occurred_on)
    return tuple(candidates), tuple(sorted(invalid)), tuple(sorted(effective))


def read_learning(
    sessions,
    household_id,
    task_id,
    principal_id,
    role: Literal["health", "meal"],
    request: LearningRead,
    *,
    clock=utcnow,
):
    now = clock()
    with sessions() as db:
        ctx = _context(db, household_id, task_id, principal_id, request.context_id, now)
        scope = MealLearningScope.model_validate(ctx.scope)
        if (request.planned_on, request.event, request.subject_id) != (
            scope.planned_on,
            scope.event,
            scope.subject_id,
        ):
            raise forbidden()
        home = db.get(Household, household_id)
        state = db.get(NightLearningState, household_id)
        identity = {
            "context_id": ctx.id,
            "profile_version": home.profile_version,
            "learning_version": state.learning_version if state is not None else 0,
        }
        # A genuine version mismatch must reach the planner as a correlated read.
        if home.profile_version != request.expected_profile_version:
            return LearningReadResult(**identity)
        hints = (
            {key: value for key, value in ctx.evidence_context.items() if key != "event_scope"}
            if role == "health"
            else {}
        )
        if state is None:
            return LearningReadResult(**identity, **hints)
        view = LearningView.model_validate(state.view)
        candidates, invalid, effective = _available(
            db, state, view, request, role, now.astimezone(SHANGHAI).date()
        )
        return LearningReadResult(
            **identity,
            **hints,
            candidates=candidates,
            retired_ids=invalid,
            effective_dates=effective,
            preparation_count=view.preparation_count,
        )


def validate_consumption(sessions, household_id, task_id, principal_id, use: NightConsumption):
    scope = planning_scope(sessions, household_id, task_id, principal_id, use.context_id)
    result = read_learning(
        sessions,
        household_id,
        task_id,
        principal_id,
        "meal",
        LearningRead(
            context_id=use.context_id,
            planned_on=scope.planned_on,
            event=scope.event,
            subject_id=scope.subject_id,
            expected_profile_version=use.profile_version,
        ),
    )
    if (
        result.profile_version != use.profile_version
        or result.learning_version != use.learning_version
        or not set(use.candidate_ids).issubset(item.candidate_id for item in result.candidates)
    ):
        raise conflict("推荐引用的偏好已变化，请刷新推荐")


def withdraw_candidate(sessions, household_id, task_id, principal_id, context_id, candidate_id):
    """Called only after the explicit, bound user confirmation in ③."""

    def withdraw(db):
        home = lock_household(db, household_id)
        ctx = _context(db, household_id, task_id, principal_id, context_id, utcnow())
        state = learning_state(db, home.id)
        if candidate_id in state.withdrawals:
            return state.learning_version
        view = LearningView.model_validate(state.view)
        if not any(item.candidate_id == candidate_id for item in view.candidates):
            raise AppError(404, "NOT_FOUND", "找不到这条偏好推测")
        state.withdrawals = state.withdrawals | {candidate_id: ctx.id}
        state.learning_version += 1
        return state.learning_version

    return run_transaction(sessions, withdraw)
