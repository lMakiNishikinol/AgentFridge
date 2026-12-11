"""提案确认与业务快照在同一家庭事务内提交。"""

from fridge_bridge.business import (
    Issue,
    Proposal,
    Versions,
    validate_binding,
    validate_confirmation,
)
from sqlalchemy import select

from app.bridge.models import BridgeProposal, BridgeProposalReview
from app.bridge.tools import (
    _TERMINAL_STATES,
    _effective_state,
    _meal_issues,
    _proposal_document,
    _validation_issues,
)
from app.core.errors import AppError
from app.core.mutations import audit, mutate
from app.core.security import new_id, utcnow
from app.inventory.models import FoodLot
from app.inventory.service import check_recipe_option
from app.profile.models import HouseholdProfile
from app.recipes.models import RecipeHistory
from app.sessions.models import Household


def _find(db, household_id, result_ref):
    row = db.scalar(
        select(BridgeProposal).where(
            BridgeProposal.id == result_ref, BridgeProposal.household_id == household_id
        )
    )
    if row is None:
        raise AppError(404, "NOT_FOUND", "提案不存在")
    return row


def _snapshot(row):
    return Proposal.model_validate(
        {
            **_proposal_document(row),
            "result_ref": row.id,
            "payload_hash": row.payload_hash,
            "proposal_version": row.proposal_version,
            "state": _effective_state(row, utcnow()),
            "hard_ok": row.hard_ok,
            "eligible_option_ids": row.eligible_option_ids,
            "review_status": row.review_status,
            "expires_at": row.expires_at,
        }
    )


def _review(db, home_id, row):
    return db.scalar(
        select(BridgeProposalReview)
        .where(
            BridgeProposalReview.proposal_id == row.id,
            BridgeProposalReview.household_id == home_id,
            BridgeProposalReview.expected_proposal_version == row.proposal_version,
            BridgeProposalReview.payload_hash == row.payload_hash,
        )
        .order_by(BridgeProposalReview.reviewed_at.desc())
        .limit(1)
    )


def _confirmable(db, home, row, proposal):
    option_issues = _meal_issues(db, home.id, row) if row.kind == "meal" else []
    review = _review(db, home.id, row)
    if review is not None and row.kind == "meal":
        option_issues.extend(
            Issue.model_validate(issue)
            for issue in review.issues
            if (issue.get("field") or "").startswith("payload.options.")
        )
    if (
        proposal.state != "reviewed"
        or row.hard_ok is not True
        or row.review_status != "passed"
        or any(
            issue.severity in {"hard", "missing"}
            for issue in _validation_issues(db, home, row, include_options=False)
        )
    ):
        return [], option_issues
    review = _review(db, home.id, row)
    if review is None or review.review_status != "passed":
        return [], option_issues
    ids = [option["option_id"] for option in row.payload.get("options", [])]
    eligible = set(row.eligible_option_ids) if row.eligible_option_ids is not None else set(ids)
    approved = (
        set(review.approved_option_ids)
        if review.approved_option_ids is not None
        else set(ids)
        if review.semantic_ok
        else set()
    )
    return [
        option
        for index, option in enumerate(ids)
        if option in eligible & approved
        and not any(
            (issue.field or "").startswith(f"payload.options.{index}.") for issue in option_issues
        )
    ], option_issues


def read_proposal(sessions, household_id, result_ref):
    from app.proposals.schemas import UserProposal

    with sessions() as db:
        row = _find(db, household_id, result_ref)
        proposal = _snapshot(row)
        home = db.get(Household, household_id)
        options, issues = _confirmable(db, home, row, proposal)
        review = _review(db, home.id, row)
        health_ready = (
            row.kind == "health"
            and proposal.state == "reviewed"
            and row.hard_ok is True
            and row.review_status == "passed"
            and review is not None
            and review.semantic_ok
            and not any(
                issue.severity in {"hard", "missing"}
                for issue in _validation_issues(db, home, row, include_options=False)
            )
        )
        return UserProposal(
            **proposal.model_dump(),
            confirmable=bool(options) if row.kind == "meal" else bool(health_ready),
            confirmable_option_ids=options,
            option_issues=issues,
        )


def _proposal_title(row):
    """列表只给可读标题：meal 取推荐（否则首个）方案标题，其余类型没有天然标题。"""
    if row.kind != "meal":
        return None
    options = row.payload.get("options") or []
    if not options:
        return None
    recommended = row.payload.get("recommended_option_id")
    chosen = next(
        (option for option in options if option.get("option_id") == recommended), options[0]
    )
    return chosen.get("title")


def list_proposals(sessions, household_id, query):
    from app.proposals.schemas import UserProposalSummary

    now = utcnow()
    conditions = [BridgeProposal.household_id == household_id]
    if query.kind is not None:
        conditions.append(BridgeProposal.kind == query.kind)
    if query.state is not None:
        # 筛选口径与读接口一致：expired 从不落库，只能由过期时间推出。
        if query.state == "expired":
            conditions.extend(
                [
                    BridgeProposal.state.not_in(_TERMINAL_STATES),
                    BridgeProposal.expires_at <= now,
                ]
            )
        elif query.state in _TERMINAL_STATES:
            conditions.append(BridgeProposal.state == query.state)
        else:
            conditions.extend(
                [BridgeProposal.state == query.state, BridgeProposal.expires_at > now]
            )
    with sessions() as db:
        rows = db.scalars(
            select(BridgeProposal)
            .where(*conditions)
            .order_by(BridgeProposal.updated_at.desc(), BridgeProposal.id.desc())
            .limit(query.limit)
            .offset(query.offset)
        ).all()
        return [
            UserProposalSummary(
                result_ref=row.id,
                kind=row.kind,
                state=_effective_state(row, now),
                review_status=row.review_status,
                title=_proposal_title(row),
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in rows
        ]


def decide(sessions, principal, result_ref, body, key, *, reject=False):
    def apply(db, home):
        row = _find(db, home.id, result_ref)
        proposal = _snapshot(row)
        if not reject and row.review_status == "blocked":
            # T05 复核未通过会落成 state=rejected；这里与用户主动拒绝分开报错。
            raise AppError(409, "PROPOSAL_REVIEW_BLOCKED", "复核未通过，不能确认")
        try:
            validate_binding(proposal, body)
            if not reject:
                validate_confirmation(
                    proposal,
                    body,
                    versions=Versions(
                        inventory_version=home.inventory_version,
                        profile_version=home.profile_version,
                    ),
                    now=utcnow(),
                )
        except ValueError as exc:
            raise AppError(
                409,
                "PROPOSAL_CONFLICT",
                "提案状态或业务资料已变化，请重新读取",
                details={"reason": str(exc)},
            ) from exc
        # 与读接口同一口径：过期提案按终止态处理，不能先 reject 成 rejected。
        state = _effective_state(row, utcnow())
        if state in _TERMINAL_STATES:
            raise AppError(
                409, "INVALID_STATE", "提案已过期" if state == "expired" else "提案已处理"
            )
        before = {"state": row.state, "payload_hash": row.payload_hash}
        if reject:
            row.state = "rejected"
            audit(db, principal, f"proposal:{result_ref}", before, {"state": row.state}, "用户拒绝")
            return {"result_ref": result_ref, "state": "rejected"}
        review = _review(db, home.id, row)
        if (
            review is None
            or review.review_status != "passed"
            or (row.kind != "meal" and not review.semantic_ok)
        ):
            raise AppError(409, "REVIEW_REQUIRED", "该版本尚未通过独立复核")
        issues = _validation_issues(db, home, row, include_options=False)
        if any(issue.severity in {"hard", "missing"} for issue in issues):
            raise AppError(
                409,
                "PROPOSAL_CONFLICT",
                "当前库存或画像已不满足提案条件",
                details={"issues": [issue.model_dump() for issue in issues]},
            )
        recipe_id = None
        now = utcnow()
        if proposal.kind == "meal":
            option = next(
                option
                for option in proposal.payload.options
                if option.option_id == body.selected_option_id
            )
            lots = db.scalars(
                select(FoodLot).where(FoodLot.household_id == home.id, FoodLot.removed_at.is_(None))
            ).all()
            eligible, _ = _confirmable(db, home, row, proposal)
            if body.selected_option_id not in eligible:
                raise AppError(
                    409, "OPTION_NOT_CONFIRMABLE", "所选方案未同时通过当前规则与独立复核"
                )
            check_recipe_option(lots, option, now)
            recipe_id = new_id("recipe")
            db.add(
                RecipeHistory(
                    id=recipe_id,
                    household_id=home.id,
                    result_ref=row.id,
                    name=option.title,
                    status="accepted",
                    mode=option.mode,
                    ingredients=[
                        f"{item.name} {item.quantity or ''}{item.unit or ''}".strip()
                        for item in option.ingredients
                    ],
                    steps=option.steps,
                    sources=[
                        source.title + " · " + source.source_ref for source in proposal.sources
                    ],
                    proposal_snapshot={
                        "proposal_version": row.proposal_version,
                        "payload_hash": row.payload_hash,
                        "selected_option": option.model_dump(mode="json"),
                        "sources": row.sources,
                    },
                    created_at=now,
                    updated_at=now,
                )
            )
            home.recipes_version += 1
        else:
            profile = db.get(HouseholdProfile, home.id)
            if profile is None:
                profile = HouseholdProfile(
                    household_id=home.id, personalized=True, targets=[], sources=[]
                )
                db.add(profile)
            changes = proposal.payload.changes.model_dump(mode="json")
            if "preferences" in changes:
                profile.explicit_preferences = changes["preferences"]
            if "excluded_foods" in changes:
                profile.restrictions = changes["excluded_foods"]
            targets = list(profile.targets or [])
            for field, label, unit in [
                ("energy_kcal_target", "每日能量目标", "kcal"),
                ("protein_g_target", "每日蛋白质目标", "g"),
            ]:
                if field in changes:
                    targets = [target for target in targets if target.get("label") != label]
                    targets.append(
                        {
                            "label": label,
                            "value": changes[field],
                            "unit": unit,
                            "source": f"用户确认提案 {row.id}",
                            "confirmed_at": now.isoformat(),
                        }
                    )
            if "vitamin_targets" in changes:
                targets = [
                    target
                    for target in targets
                    if not str(target.get("label", "")).startswith("维生素 ")
                ]
                targets.extend(
                    {
                        "label": "维生素 " + item["vitamin_id"],
                        "value": item["value"],
                        "unit": item["unit"],
                        "source": item["source_ref"],
                        "confirmed_at": now.isoformat(),
                    }
                    for item in changes["vitamin_targets"]
                )
            profile.targets = targets
            profile.sources = [*(profile.sources or []), f"用户确认提案 {row.id}"]
            profile.personalized = True
            home.profile_version += 1
        row.state = "confirmed"
        row.updated_at = now
        audit(
            db,
            principal,
            f"proposal:{result_ref}",
            before,
            {"state": row.state, "selected_option_id": body.selected_option_id},
            "用户明确确认",
        )
        return {
            "result_ref": row.id,
            "selected_option_id": body.selected_option_id,
            "recipe_history_id": recipe_id,
            "profile_version": home.profile_version,
            "inventory_version": home.inventory_version,
        }

    return mutate(
        sessions,
        principal,
        key,
        f"proposal.{'reject' if reject else 'confirm'}:{result_ref}",
        body.model_dump(mode="json"),
        apply,
    )
