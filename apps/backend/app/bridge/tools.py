"""本地业务下行工具 T01—T07 的确定性实现。

通道语义（`apps/connector/README.md`）：

- 写工具以 `operation_id` 为本地幂等键，重复调用返回同一结果；内容哈希只覆盖
  `tool` 与已规范化的 `business`，不掺 `execution_id`，这样 relay 换投递批次重发同一
  操作时仍能核对，不会把重投误判成冲突。
- 对账查询返回 `committed` + 原结果，或 `not_started`（可安全按原标识重试）。
- 业务拒绝（版本冲突、不可复核等）是 2xx + `ok=false`：connector 只把 2xx 当作确定
  结果并写回执；传输级与鉴权级失败才用非 2xx 包络。

所有语义都读写 PostgreSQL：库存取 `food_lots`，画像取 `households`／`household_profiles`，
提案与复核取 `bridge_proposals`／`bridge_proposal_reviews`，写回批次取
`bridge_profile_commits`。未知信息一律保持未知并报 `missing_fields`，不补默认值。
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from fridge_bridge.business import (
    ContextLot,
    ContextResult,
    HealthChanges,
    InferredUpdate,
    Issue,
    Nutrients,
    NutritionEstimate,
    NutritionResult,
    ProfileCommit,
    ProfileCommitted,
    ProfileSnapshot,
    Proposal,
    ProposalBinding,
    ProposalCreate,
    ProposalCreated,
    ProposalRef,
    ReviewRecord,
    ReviewResult,
    SourceRef,
    ValidationResult,
    Versions,
    proposal_hash,
)
from fridge_bridge.contracts import digest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bridge.models import (
    BridgeProfileCommit,
    BridgeProposal,
    BridgeProposalReview,
    ToolOperation,
)
from app.bridge.schemas import ToolEnvelope
from app.core.config import Settings
from app.core.errors import AppError
from app.core.protocol import ErrorBody
from app.core.security import new_id, utcnow
from app.inventory.models import FoodLot
from app.nutrition.schemas import Nutrition
from app.profile.models import HouseholdProfile
from app.sessions.models import Household

# 提案有效期：超过后 T03／T04／T05／T07 都按过期处理，不静默延长。
PROPOSAL_TTL = timedelta(hours=24)
INVENTORY_LIMIT = 1000
_TERMINAL_STATES = frozenset({"confirmed", "rejected", "expired"})
_NUTRIENT_FIELDS = (
    ("energy", "energy_kcal"),
    ("protein", "protein_g"),
    ("fat", "fat_g"),
    ("carbs", "carbs_g"),
    ("sodium", "sodium_mg"),
)
_BLOCKING = frozenset({"hard", "missing"})


@dataclass(frozen=True)
class ToolCall:
    """一次下行调用：传输标识来自请求包络，business 已按工具 DTO 规范化。"""

    execution_id: str
    operation_id: str | None
    request_id: str
    context_id: str
    business: dict[str, Any]


# ---- 包络与数值工具 ----


def _ok(data) -> ToolEnvelope:
    document = data.model_dump(mode="json") if hasattr(data, "model_dump") else data
    return ToolEnvelope(ok=True, data=document)


def _failure(code: str, message: str, **details) -> ToolEnvelope:
    return ToolEnvelope(
        ok=False,
        data=None,
        error=ErrorBody(code=code, message=message, details=details or None),
    )


def _amount(value: Decimal | str | None) -> str | None:
    """按下行契约的 Amount 形态输出；无法安全表达时返回 None（保持未知，不补零）。"""
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if number <= 0:
        return None
    quantized = number.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    text = format(quantized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if len(text.partition(".")[0]) > 14:
        return None
    return text or None


def _add_missing(bucket: list[str], name: str) -> None:
    if name not in bucket and len(bucket) < 30:
        bucket.append(name)


# ---- 家庭解析与写事务 ----


def _household_id(settings: Settings, db: Session) -> str:
    """单家庭单冰箱 MVP：优先取显式配置，否则要求库中恰好只有一个家庭。"""
    configured = settings.connector_household_id
    if configured is not None:
        if db.get(Household, configured) is None:
            raise AppError(404, "NOT_FOUND", "下行通道配置的家庭不存在")
        return configured
    identities = db.scalars(select(Household.id)).all()
    if not identities:
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "尚未初始化家庭")
    if len(identities) > 1:
        raise AppError(409, "AMBIGUOUS_HOUSEHOLD", "单家庭 MVP 需要显式配置下行通道家庭")
    return identities[0]


class _WriteSession:
    """写路径统一锁序：家庭行 → operation 行 → 领域行，隔离级别退回 READ COMMITTED。"""

    def __init__(self, session_factory):
        self._context = session_factory.begin()

    def __enter__(self) -> Session:
        db = self._context.__enter__()
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        return db

    def __exit__(self, *exc_info):
        return self._context.__exit__(*exc_info)


# ---- 幂等执行与对账 ----


def execute_write(
    session_factory, settings: Settings, *, tool: str, call: ToolCall, handler
) -> ToolEnvelope:
    """按 operation_id 幂等执行写工具，并把结果（含业务拒绝）落库以便对账重放。"""
    payload_hash = digest({"tool": tool, "business": call.business})
    with _WriteSession(session_factory) as db:
        household_id = _household_id(settings, db)
        home = db.scalar(select(Household).where(Household.id == household_id).with_for_update())
        if home is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        previous = db.scalar(
            select(ToolOperation)
            .where(
                ToolOperation.household_id == home.id,
                ToolOperation.tool == tool,
                ToolOperation.operation_id == call.operation_id,
            )
            .with_for_update()
        )
        if previous is not None:
            if previous.payload_hash != payload_hash:
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "同一 operation_id 对应了不同内容")
            return ToolEnvelope.model_validate(previous.result_data)
        envelope = handler(db, home)
        db.add(
            ToolOperation(
                id=new_id("op"),
                household_id=home.id,
                tool=tool,
                operation_id=call.operation_id,
                payload_hash=payload_hash,
                result_data=envelope.model_dump(mode="json"),
            )
        )
        db.flush()
        return envelope


def lookup_operation(
    session_factory, settings: Settings, *, tool: str, operation_id: str
) -> dict[str, Any]:
    """对账：只按 operation_id 判定，未登记即确认未开始。"""
    with session_factory() as db:
        household_id = _household_id(settings, db)
        row = db.scalar(
            select(ToolOperation).where(
                ToolOperation.household_id == household_id,
                ToolOperation.tool == tool,
                ToolOperation.operation_id == operation_id,
            )
        )
        if row is None:
            return {"state": "not_started"}
        return {"state": "committed", "result": row.result_data}


# ---- 提案读取与有效期 ----


def _effective_state(row: BridgeProposal, now: datetime) -> str:
    if row.state in _TERMINAL_STATES:
        return row.state
    return "expired" if row.expires_at <= now else row.state


def _proposal_document(row: BridgeProposal) -> dict[str, Any]:
    return {
        "kind": row.kind,
        "payload": row.payload,
        "sources": row.sources,
        "expected_versions": row.expected_versions,
    }


def _load_proposal(db: Session, household_id: str, result_ref: str) -> BridgeProposal | None:
    row = db.get(BridgeProposal, result_ref)
    if row is None or row.household_id != household_id:
        return None
    return row


def _binding_conflict(binding: ProposalBinding, row: BridgeProposal) -> ToolEnvelope | None:
    if (row.proposal_version, row.payload_hash) != (
        binding.expected_proposal_version,
        binding.payload_hash,
    ):
        return _failure(
            "PROPOSAL_CONFLICT",
            "提案版本或内容哈希与复核绑定不一致",
            current_version=row.proposal_version,
            payload_hash=row.payload_hash,
        )
    return None


# ---- T01 fridge_context ----


def _explicit_profile(row: HouseholdProfile | None) -> tuple[HealthChanges | None, bool]:
    if row is None:
        return None, False
    preferences = [item for item in (row.explicit_preferences or []) if isinstance(item, str)]
    restrictions = [item for item in (row.restrictions or []) if isinstance(item, str)]
    changes = {}
    if preferences or restrictions:
        changes.update(preferences=preferences[:100], excluded_foods=restrictions[:100])
    for target in row.targets or []:
        if target.get("confirmed_at") and target.get("value") is not None:
            field = {
                "每日能量目标": "energy_kcal_target",
                "每日蛋白质目标": "protein_g_target",
            }.get(target.get("label"))
            if field:
                changes[field] = target["value"]
    if not changes:
        return None, False
    try:
        return HealthChanges.model_validate(changes), True
    except ValidationError:
        # 存量自由文本超出契约长度时不猜测语义，交给 missing_fields 提示重新确认。
        return None, True


def _inferred_profile(row: HouseholdProfile | None) -> tuple[list[InferredUpdate], bool]:
    updates: list[InferredUpdate] = []
    dropped = False
    for value in (row.inferred if row else []) or []:
        try:
            updates.append(InferredUpdate.model_validate(value))
        except ValidationError:
            dropped = True
    return updates[:100], dropped


def fridge_context(session_factory, settings: Settings, call: ToolCall) -> ToolEnvelope:
    with session_factory() as db:
        household_id = _household_id(settings, db)
        home = db.get(Household, household_id)
        if home is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        lots = db.scalars(
            select(FoodLot)
            .where(FoodLot.household_id == household_id, FoodLot.removed_at.is_(None))
            .order_by(FoodLot.id)
            .limit(INVENTORY_LIMIT)
        ).all()
        inventory: list[ContextLot] = []
        missing: list[str] = []
        for lot in lots:
            quantity = _amount(lot.quantity)
            try:
                inventory.append(
                    ContextLot(
                        lot_id=lot.id,
                        name=lot.name,
                        quantity=quantity,
                        # 数量未知时不同时输出单位，避免表达"有单位但无数量"的伪事实。
                        unit=lot.unit if quantity is not None else None,
                        category=lot.category,
                        expires_at=lot.expires_at,
                        # 桥接级营养记录需要来源与版本，库存侧未保存时不编造，保持未知。
                        nutrition=None,
                    )
                )
            except ValidationError:
                _add_missing(missing, "inventory_lot_invalid")
        profile_row = db.get(HouseholdProfile, household_id)
        explicit, mapped = _explicit_profile(profile_row)
        inferred, dropped = _inferred_profile(profile_row)
        if mapped and explicit is None:
            _add_missing(missing, "profile_explicit")
        if dropped:
            _add_missing(missing, "profile_inferred_partial")
        if not (profile_row and profile_row.personalized):
            _add_missing(missing, "personalized_profile")
        return _ok(
            ContextResult(
                # context_id 回显调用方绑定：connector 用它校验同一家庭与上下文。
                context_id=call.context_id,
                versions=Versions(
                    inventory_version=home.inventory_version,
                    profile_version=home.profile_version,
                ),
                inventory=inventory,
                profile=ProfileSnapshot(explicit=explicit, inferred=inferred),
                candidates=[],
                evidence=[],
                missing_fields=missing,
            )
        )


# ---- T02 fridge_proposal_create ----


def _initial_state(proposal: ProposalCreate) -> str:
    gaps = getattr(proposal.payload, "missing_fields", None) or []
    return "needs_input" if gaps else "draft"


def fridge_proposal_create(session_factory, settings: Settings, call: ToolCall) -> ToolEnvelope:
    def handler(db: Session, home: Household) -> ToolEnvelope:
        proposal = ProposalCreate.model_validate(call.business)
        document = proposal.model_dump(mode="json")
        now = utcnow()
        result_ref = new_id("prop")
        state = _initial_state(proposal)
        row = BridgeProposal(
            id=result_ref,
            household_id=home.id,
            context_id=call.context_id,
            kind=proposal.kind,
            payload=document["payload"],
            sources=document["sources"],
            expected_versions=document["expected_versions"],
            payload_hash=proposal_hash(proposal),
            proposal_version=1,
            state=state,
            hard_ok=None,
            review_status="not_required",
            expires_at=now + PROPOSAL_TTL,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        return _ok(
            ProposalCreated(
                result_ref=result_ref,
                payload_hash=row.payload_hash,
                proposal_version=row.proposal_version,
                state=state,
            )
        )

    return execute_write(
        session_factory, settings, tool="fridge_proposal_create", call=call, handler=handler
    )


# ---- T03 fridge_proposal_get ----


def fridge_proposal_get(session_factory, settings: Settings, call: ToolCall) -> ToolEnvelope:
    with session_factory() as db:
        household_id = _household_id(settings, db)
        reference = ProposalRef.model_validate(call.business)
        row = _load_proposal(db, household_id, reference.result_ref)
        if row is None:
            return _failure("PROPOSAL_NOT_FOUND", "提案不存在")
        now = utcnow()
        document = {
            **_proposal_document(row),
            "result_ref": row.id,
            "payload_hash": row.payload_hash,
            "proposal_version": row.proposal_version,
            "state": _effective_state(row, now),
            "hard_ok": row.hard_ok,
            "eligible_option_ids": row.eligible_option_ids,
            "review_status": row.review_status,
            "expires_at": row.expires_at,
        }
        # Proposal 会按同一 proposal_hash 复核内容，重建失败说明存储内容被篡改。
        return _ok(Proposal.model_validate(document))


# ---- T04 fridge_proposal_validate ----


def _meal_issues(db: Session, household_id: str, row: BridgeProposal) -> list[Issue]:
    from app.inventory.service import check_recipe_option

    lots = db.scalars(
        select(FoodLot).where(FoodLot.household_id == household_id, FoodLot.removed_at.is_(None))
    ).all()
    issues = []
    for index, option in enumerate((row.payload or {}).get("options", [])):
        try:
            check_recipe_option(lots, option, utcnow())
        except AppError as exc:
            issues.append(
                Issue(
                    code=exc.code,
                    message=exc.message,
                    field=f"payload.options.{index}.ingredients",
                    severity="missing",
                )
            )
    return issues


def _validation_issues(
    db: Session, home: Household, row: BridgeProposal, *, include_options=True
) -> list[Issue]:
    now = utcnow()
    state = _effective_state(row, now)
    issues: list[Issue] = []
    if state == "expired":
        issues.append(
            Issue(code="PROPOSAL_EXPIRED", message="提案已过期，需要重新生成", severity="hard")
        )
    elif state in {"confirmed", "rejected"}:
        issues.append(
            Issue(code="PROPOSAL_STATE_INVALID", message="提案已终结，不能再校验", severity="hard")
        )
    expected = row.expected_versions or {}
    if expected.get("profile_version") != home.profile_version:
        issues.append(
            Issue(
                code="PROFILE_VERSION_CONFLICT",
                message=f"画像版本已变化（当前 {home.profile_version}）",
                field="expected_versions.profile_version",
                severity="hard",
            )
        )
    if row.kind == "meal":
        if expected.get("inventory_version") != home.inventory_version:
            issues.append(
                Issue(
                    code="INVENTORY_VERSION_CONFLICT",
                    message=f"库存版本已变化（当前 {home.inventory_version}）",
                    field="expected_versions.inventory_version",
                    severity="hard",
                )
            )
        if include_options:
            issues.extend(_meal_issues(db, home.id, row))
    return issues[:100]


def fridge_proposal_validate(session_factory, settings: Settings, call: ToolCall) -> ToolEnvelope:
    binding = ProposalBinding.model_validate(call.business)
    with _WriteSession(session_factory) as db:
        household_id = _household_id(settings, db)
        row = _load_proposal(db, household_id, binding.result_ref)
        if row is None:
            return _failure("PROPOSAL_NOT_FOUND", "提案不存在")
        conflict = _binding_conflict(binding, row)
        if conflict is not None:
            return conflict
        home = db.get(Household, household_id)
        if home is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        issues = _validation_issues(db, home, row, include_options=False)
        option_issues = _meal_issues(db, home.id, row) if row.kind == "meal" else []
        options = (row.payload or {}).get("options", [])
        eligible = (
            [
                option["option_id"]
                for index, option in enumerate(options)
                if not any(
                    issue.severity in _BLOCKING
                    and (issue.field or "").startswith(f"payload.options.{index}.")
                    for issue in option_issues
                )
            ]
            if row.kind == "meal"
            else None
        )
        hard_ok = not any(issue.severity in _BLOCKING for issue in issues) and (
            bool(eligible) if row.kind == "meal" else True
        )
        if getattr(
            ProposalCreate.model_validate(_proposal_document(row)).payload, "missing_fields", []
        ):
            hard_ok = False
        row.eligible_option_ids = eligible if hard_ok else [] if row.kind == "meal" else None
        if not hard_ok:
            issues = [*issues, *option_issues][:100]
        row.hard_ok = hard_ok
        row.updated_at = utcnow()
        db.flush()
        return _ok(
            ValidationResult(
                result_ref=row.id,
                proposal_version=row.proposal_version,
                payload_hash=row.payload_hash,
                hard_ok=hard_ok,
                eligible_option_ids=row.eligible_option_ids,
                option_issues=option_issues,
                issues=issues,
            )
        )


# ---- T05 fridge_review_record ----


def fridge_review_record(session_factory, settings: Settings, call: ToolCall) -> ToolEnvelope:
    def handler(db: Session, home: Household) -> ToolEnvelope:
        review = ReviewRecord.model_validate(call.business)
        row = _load_proposal(db, home.id, review.result_ref)
        if row is None:
            return _failure("PROPOSAL_NOT_FOUND", "提案不存在")
        conflict = _binding_conflict(review, row)
        if conflict is not None:
            return conflict
        now = utcnow()
        if _effective_state(row, now) == "expired":
            return _failure("PROPOSAL_EXPIRED", "提案已过期，不能记录复核")
        if row.hard_ok is not True:
            return _failure(
                "PROPOSAL_NOT_REVIEWABLE",
                "提案尚未通过确定性校验，不能进入独立复核",
                hard_ok=row.hard_ok,
            )
        approved = None
        if row.kind == "meal":
            known = {option["option_id"] for option in row.payload["options"]}
            eligible = (
                set(row.eligible_option_ids) if row.eligible_option_ids is not None else known
            )
            approved = (
                review.approved_option_ids
                if review.approved_option_ids is not None
                else sorted(eligible)
                if review.semantic_ok
                else []
            )
            if len(set(approved)) != len(approved) or set(approved) - eligible:
                return _failure("OPTION_REVIEW_INVALID", "复核通过项不属于当前 T04 合格集合")
            if any(
                issue.severity in _BLOCKING
                and not (issue.field or "").startswith("payload.options.")
                for issue in review.issues
            ):
                approved = []
        elif review.approved_option_ids:
            return _failure("OPTION_REVIEW_INVALID", "画像提案不能携带菜谱选项")
        status = (
            "passed"
            if (bool(approved) if row.kind == "meal" else review.semantic_ok)
            else "blocked"
        )
        db.add(
            BridgeProposalReview(
                id=new_id("review"),
                household_id=home.id,
                proposal_id=row.id,
                context_id=call.context_id,
                review_status=status,
                semantic_ok=review.semantic_ok,
                approved_option_ids=approved,
                issues=[issue.model_dump(mode="json") for issue in review.issues],
                expected_proposal_version=review.expected_proposal_version,
                payload_hash=review.payload_hash,
                reviewed_at=now,
            )
        )
        row.review_status = status
        row.state = "reviewed" if status == "passed" else "rejected"
        row.updated_at = now
        db.flush()
        return _ok(
            ReviewResult(
                result_ref=row.id,
                proposal_version=row.proposal_version,
                payload_hash=row.payload_hash,
                review_status=status,
                approved_option_ids=approved,
                issues=review.issues,
            )
        )

    return execute_write(
        session_factory, settings, tool="fridge_review_record", call=call, handler=handler
    )


# ---- T06 fridge_nutrition_estimate ----


def _lot_nutrition(lot: FoodLot) -> Nutrition | None:
    if not isinstance(lot.nutrition, dict):
        return None
    try:
        return Nutrition.model_validate(lot.nutrition)
    except ValidationError:
        return None


def _nutrition_sources(scaled: list[tuple[FoodLot, Decimal]]) -> list[SourceRef]:
    sources: dict[str, SourceRef] = {}
    for lot, _ in scaled:
        if lot.id in sources:
            continue
        sources[lot.id] = SourceRef(
            source_ref=lot.id,
            kind="database",
            title=lot.name,
            version=str(lot.version),
            observed_at=lot.stored_at or utcnow(),
            evidence_refs=[],
        )
    return list(sources.values())


def fridge_nutrition_estimate(session_factory, settings: Settings, call: ToolCall) -> ToolEnvelope:
    estimate = NutritionEstimate.model_validate(call.business)
    with session_factory() as db:
        household_id = _household_id(settings, db)
        lots = db.scalars(
            select(FoodLot).where(
                FoodLot.household_id == household_id, FoodLot.removed_at.is_(None)
            )
        ).all()
        by_id = {lot.id: lot for lot in lots}
        by_name: dict[str, FoodLot] = {}
        for lot in lots:
            by_name.setdefault(lot.name, lot)
        # 只有请求基准与存量记录都是每 100 克、且本次给出克重时才做乘算；
        # 其余组合不做任何隐含换算，明确保持未知。
        scale_ok = estimate.basis.kind == "per_100g"
        scaled: list[tuple[FoodLot, Decimal]] = []
        missing: list[str] = []
        for item in estimate.items:
            lot = by_id.get(item.lot_id) if item.lot_id is not None else by_name.get(item.name)
            if lot is None:
                _add_missing(missing, "nutrition_source")
                continue
            record = _lot_nutrition(lot)
            if record is None:
                _add_missing(missing, "nutrition_source")
                continue
            if record.basis_kind != "per_100g":
                _add_missing(missing, "nutrition_basis")
                continue
            if not scale_ok or item.quantity is None or item.unit != "g":
                _add_missing(missing, "nutrition_basis")
                continue
            scaled.append((lot, Decimal(item.quantity) / Decimal(100)))
        # 只有每个食材都能换算时才给合计；否则部分合计会把"缺一点"报成"完整一餐"。
        complete = bool(scaled) and len(scaled) == len(estimate.items)
        values: dict[str, str | None] = dict.fromkeys(
            (business_name for _, business_name in _NUTRIENT_FIELDS), None
        )
        if complete:
            for web_name, business_name in _NUTRIENT_FIELDS:
                total: Decimal | None = Decimal(0)
                for lot, factor in scaled:
                    record = _lot_nutrition(lot)
                    raw = getattr(record, web_name) if record is not None else None
                    if raw is None:
                        total = None
                        break
                    total += Decimal(raw) * factor
                values[business_name] = _amount(total) if total is not None else None
        for web_name, business_name in _NUTRIENT_FIELDS:
            if values[business_name] is None:
                _add_missing(missing, f"nutrition.{web_name}")
        known = any(value is not None for value in values.values())
        return _ok(
            NutritionResult(
                nutrients=Nutrients(**values),
                basis=estimate.basis,
                sources=_nutrition_sources(scaled) if known else [],
                missing_fields=missing,
                estimated=True,
            )
        )


# ---- T07 fridge_profile_commit ----


def _merge_inferred(current: list[dict], updates: list[dict]) -> tuple[list[dict], list[dict]]:
    known = {(item.get("key"), item.get("value")) for item in current}
    added = [
        {key: update.get(key) for key in ("key", "value", "evidence_ids")}
        for update in updates
        if (update.get("key"), update.get("value")) not in known
    ]
    return [*current, *added], added


def fridge_profile_commit(session_factory, settings: Settings, call: ToolCall) -> ToolEnvelope:
    def handler(db: Session, home: Household) -> ToolEnvelope:
        commit = ProfileCommit.model_validate(call.business)
        row = _load_proposal(db, home.id, commit.result_ref)
        if row is None:
            return _failure("PROPOSAL_NOT_FOUND", "提案不存在")
        conflict = _binding_conflict(commit, row)
        if conflict is not None:
            return conflict
        if row.kind != "profile_inference":
            return _failure("BACKGROUND_SCOPE_INVALID", "只有画像推测提案可以写回画像")
        # 同一批次的重放先于版本判定：批次已落地时直接回放原结论。
        previous = db.scalar(
            select(BridgeProfileCommit).where(
                BridgeProfileCommit.household_id == home.id,
                BridgeProfileCommit.batch_id == commit.batch_id,
            )
        )
        if previous is not None:
            if previous.proposal_id != row.id:
                return _failure("BATCH_CONFLICT", "同一批次已写入其他提案")
            return _ok(
                ProfileCommitted(
                    result_ref=row.id,
                    batch_id=previous.batch_id,
                    outcome=previous.outcome,
                    profile_version=previous.profile_version,
                )
            )
        now = utcnow()
        state = _effective_state(row, now)
        if state == "expired":
            return _failure("PROPOSAL_EXPIRED", "提案已过期，不能写回画像")
        if (
            state != "reviewed"
            or row.hard_ok is not True
            or row.review_status not in {"passed", "not_required"}
        ):
            return _failure(
                "PROPOSAL_NOT_COMMITTABLE",
                "提案未满足写回条件（需先通过校验与独立复核）",
                state=state,
                review_status=row.review_status,
            )
        if commit.expected_profile_version != home.profile_version:
            return _failure(
                "PROFILE_VERSION_CONFLICT",
                "画像版本已变化，请刷新后重试",
                current_version=home.profile_version,
            )
        profile = db.get(HouseholdProfile, home.id)
        if profile is None:
            profile = HouseholdProfile(
                household_id=home.id,
                personalized=False,
                explicit_preferences=[],
                restrictions=[],
                targets=[],
                inferred=[],
                sources=[],
            )
            db.add(profile)
            db.flush()
        current = [item for item in (profile.inferred or []) if isinstance(item, dict)]
        merged, added = _merge_inferred(current, (row.payload or {}).get("inferred_updates") or [])
        outcome = "changed" if added else "no_change"
        if added:
            profile.inferred = merged
            # 只追加推测，不动用户已确认的显式偏好与限制。
            home.profile_version += 1
        db.add(
            BridgeProfileCommit(
                id=new_id("commit"),
                household_id=home.id,
                batch_id=commit.batch_id,
                proposal_id=row.id,
                outcome=outcome,
                profile_version=home.profile_version,
                committed_at=now,
            )
        )
        row.state = "confirmed"
        row.updated_at = now
        db.flush()
        return _ok(
            ProfileCommitted(
                result_ref=row.id,
                batch_id=commit.batch_id,
                outcome=outcome,
                profile_version=home.profile_version,
            )
        )

    return execute_write(
        session_factory, settings, tool="fridge_profile_commit", call=call, handler=handler
    )
