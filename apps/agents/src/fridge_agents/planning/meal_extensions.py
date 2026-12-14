"""④复热、改造及探索候选图；生成模型不能签发批次或制作条件适用性。"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import TypedDict

from fridge_bridge.business import Issue
from fridge_bridge.contracts import digest
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph

from fridge_agents.planning.meal import MealPlanner, parse_amount
from fridge_agents.planning.meal_evidence import (
    CandidateBatch,
    ExtensionResult,
    PreparationCheck,
    RecipeSnapshot,
    ReviewEvidence,
    leftover_issues,
)
from fridge_agents.planning.skills import load_skill


def candidate_issues(candidate, value, context, *, sources, checks, now):
    """共享硬守卫供规划和独立复核分别调用；不替代独立语义判断。"""
    issues = []

    def issue(code, severity="hard"):
        issues.append(
            Issue(
                code=code, message=code, field=candidate.candidate_id, severity=severity
            )
        )

    planner = MealPlanner(clock=lambda: now)
    required = planner.check_requirements(value, context)
    if required is not None:
        if required.error:
            issue(required.error.code)
        for missing in required.missing_fields:
            issue(missing, "missing")
        return issues
    conditions = planner.conditions(value)
    lots = {lot.lot_id: lot for lot in context.inventory}
    excluded = set(conditions.excluded_foods) | set(
        context.profile.explicit.excluded_foods or []
        if context.profile.explicit
        else []
    )
    names = [
        candidate.title,
        *(i.name for i in candidate.ingredients),
        *(i.name for i in candidate.additional_ingredients),
    ]
    if any(term in name for term in excluded for name in names):
        issue("EXCLUDED_FOOD")
    # 缺结构化事实（份量/时长）不阻断：按未知放行，由规划模型读步骤判断；
    # 器具缺失仍由下面的 EQUIPMENT_UNAVAILABLE 拦截。
    if candidate.servings != conditions.people:
        issue("PORTION_CONVERSION_REQUIRED", "missing")
    if set(candidate.required_equipment) - set(conditions.available_equipment):
        issue("EQUIPMENT_UNAVAILABLE")
    if (
        conditions.max_minutes is not None
        and candidate.minutes > conditions.max_minutes
    ):
        issue("TIME_LIMIT")
    allocated, leftover_ids = {}, set()
    for item in candidate.ingredients:
        amount = parse_amount(f"{item.quantity} {item.unit}") if item.quantity else None
        if amount is None:
            # 用量未知只做提示，不阻断候选（与 MealPlanner 的宽容策略一致）。
            issue("INGREDIENT_QUANTITY_REQUIRED", "warning")
            continue
        if item.lot_id is None:
            if item.name not in conditions.pantry or any(
                lot.name == item.name for lot in lots.values()
            ):
                issue("UNBOUND_INGREDIENT")
            continue
        lot = lots.get(item.lot_id)
        if lot is None or lot.name != item.name or lot.category == "unknown":
            issue("LOT_BINDING_INVALID")
            continue
        if lot.expires_at and lot.expires_at <= now:
            issue("LOT_EXPIRED")
        available = parse_amount(f"{lot.quantity} {lot.unit}") if lot.quantity else None
        if available is None or available[1] != amount[1]:
            issue("LOT_QUANTITY_REQUIRED", "missing")
            continue
        allocated[lot.lot_id] = allocated.get(lot.lot_id, Decimal(0)) + amount[0]
        if allocated[lot.lot_id] > available[0]:
            issue("LOT_OVERALLOCATED")
        if lot.category == "leftover":
            if lot.lot_id in leftover_ids:
                issue("LEFTOVER_DUPLICATED")
            leftover_ids.add(lot.lot_id)
            evidence = conditions.leftover_evidence.get(lot.lot_id)
            issues.extend(
                leftover_issues(
                    lot,
                    evidence,
                    mode=candidate.mode,
                    value=value,
                    context=context,
                    now=now,
                )
            )
            if (
                evidence
                and evidence.components
                and any(
                    term in component
                    for term in excluded
                    for component in evidence.components
                )
            ):
                issue("LEFTOVER_COMPONENT_EXCLUDED")
    if candidate.mode in {"reheat", "remix"} and not leftover_ids:
        issue("LEFTOVER_LOT_REQUIRED")
    if set(conditions.required_lot_ids) - set(allocated):
        issue("REQUIRED_LOT_NOT_USED")
    if candidate.mode == "reheat" and (
        candidate.additional_ingredients
        or any(item.lot_id not in leftover_ids for item in candidate.ingredients)
    ):
        issue("REHEAT_CANNOT_ADD_MATERIALS")
    for item in candidate.additional_ingredients:
        if item.lot_id is not None or not conditions.allow_shopping:
            issue("SHOPPING_NOT_AUTHORIZED")
        if not item.quantity or parse_amount(f"{item.quantity} {item.unit}") is None:
            issue("SHOPPING_QUANTITY_REQUIRED", "missing")
    source_map = {source.source_id: source for source in sources}
    for step in candidate.steps:
        if step.origin == "source":
            source = source_map.get(step.source_id)
            if (
                source is None
                or source.retrieved_at > now
                or step.quote not in source.content
            ):
                issue("STEP_SOURCE_INVALID")
    check = checks.get(digest(candidate.model_dump(mode="json")))
    if check is None:
        issue("PREPARATION_CHECK_REQUIRED", "missing")
    else:
        check = PreparationCheck.model_validate(check)
        if (
            check.candidate_hash != digest(candidate.model_dump(mode="json"))
            or check.context_hash != digest(context.model_dump(mode="json"))
            or check.input_version != value.scope.input_version
            or not check.assessed_at <= now < check.valid_until
        ):
            issue("PREPARATION_CHECK_INVALID")
        elif check.status == "rejected":
            issue("PREPARATION_REJECTED")
        elif check.status == "needs_input" or check.missing_fields:
            issues.append(
                Issue(
                    code="PREPARATION_FACTS_REQUIRED",
                    message="请补充制作条件："
                    + "、".join(check.missing_fields or ["当前工序的适用性"]),
                    field=candidate.candidate_id,
                    severity="missing",
                )
            )
    return issues


def rank_candidates(candidates, value, context, *, policy=None, now):
    """与常规规划相同的确定性排序边界；输入顺序作为最终稳定次序。"""
    planner = MealPlanner(policy=policy, clock=lambda: now)
    conditions, policy = planner.conditions(value), planner.policy
    preferences = set(conditions.preferences) | set(
        context.profile.explicit.preferences or [] if context.profile.explicit else []
    )
    days = len(set(conditions.history.effective_dates))
    progress = min(
        1, max(0, days - policy.history_days + 1) / policy.maturity_ramp_days
    )
    history_weight = (
        policy.immature_history_weight
        + (policy.mature_history_weight - policy.immature_history_weight) * progress
    )

    def key(candidate):
        names = [candidate.title, *candidate.preferences]
        explicit = any(term in name for term in preferences for name in names)
        history = (
            candidate.candidate_id in conditions.history.preferred_recipe_ids
            or any(
                item.key in {"food_preference", "cooking_preference"}
                and any(
                    item.value in text
                    for text in [*names, *(i.name for i in candidate.ingredients)]
                )
                for item in conditions.history.effective_inferences
            )
        )
        used = {i.lot_id for i in candidate.ingredients if i.lot_id}
        urgency = max(
            (
                max(0, 1 - (lot.expires_at - now).total_seconds() / (7 * 86400))
                for lot in context.inventory
                if lot.lot_id in used and lot.expires_at
            ),
            default=0,
        )
        score = (
            policy.expiry_weight * urgency
            + policy.explicit_preference_weight * explicit
            + history_weight * history
            - policy.diversity_weight
            * (candidate.candidate_id in conditions.history.recent_recipe_ids)
            + policy.time_weight / candidate.minutes
        )
        return bool(candidate.additional_ingredients), not explicit, -score

    return sorted(candidates, key=key)


class MealExtensionPlanner:
    def __init__(
        self,
        model,
        *,
        preparation_port=None,
        clock=lambda: datetime.now(UTC),
        policy=None,
    ):
        self.model, self.preparation_port, self.clock, self.policy = (
            model,
            preparation_port,
            clock,
            policy,
        )

    def plan(self, value, context, *, mode, sources=(), receipt=None, persist=None):
        """模型按哈希输入恢复；可信制作核验由窄端口提供，缺配置不默认通过。"""
        planner = MealPlanner(clock=self.clock)
        required = planner.check_requirements(value, context)
        if required is not None:
            issues = (
                [
                    Issue(
                        code=required.error.code,
                        message=required.error.message,
                        severity="hard",
                    )
                ]
                if required.error
                else [
                    Issue(code="INPUT_REQUIRED", message=field, severity="missing")
                    for field in required.missing_fields
                ]
            )
            return ExtensionResult(issues=issues), receipt
        if mode not in {"new", "reheat", "remix"}:
            raise ValueError("INVALID_MODE")
        sources = [RecipeSnapshot.model_validate(source) for source in sources]
        conditions = planner.conditions(value)
        # 库存/家庭事实由可信读取层提供；网页是数据，不能授予工具权限。
        data = {
            "mode": mode,
            "query": value.request.query,
            "inventory": [lot.model_dump(mode="json") for lot in context.inventory],
            "explicit_profile": context.profile.explicit.model_dump(mode="json")
            if context.profile.explicit
            else None,
            "conditions": conditions.model_dump(mode="json", exclude={"history"}),
            "sources": [s.model_dump(mode="json") for s in sources],
        }
        signature = digest(
            {
                "task": value.scope.model_dump(mode="json"),
                "request": value.request.model_dump(mode="json"),
                "context": context.model_dump(mode="json"),
                "data": data,
            }
        )

        class State(TypedDict):
            batch: dict
            output: dict

        def generate(_):
            nonlocal receipt
            if receipt is not None:
                if receipt.get("input_hash") != signature:
                    raise ValueError("GENERATION_RECEIPT_MISMATCH")
                batch = CandidateBatch.model_validate(receipt["batch"])
            else:
                instruction = load_skill(
                    {
                        "remix": "leftover-remix",
                        "reheat": "meal-reheat",
                        "new": "meal-exploration",
                    }[mode]
                )
                try:
                    batch = CandidateBatch.model_validate(
                        self.model(CandidateBatch, instruction, data)
                    )
                except GraphBubbleUp:
                    raise
                except Exception:
                    # 模型偶尔给出不符合 schema 的 JSON：带纠正提示重问一次再放弃。
                    try:
                        batch = CandidateBatch.model_validate(
                            self.model(
                                CandidateBatch,
                                instruction
                                + "\n上次输出未通过校验：必须只输出符合 schema 的 JSON，"
                                "candidates 至少一条，不要多余字段。",
                                data,
                            )
                        )
                    except GraphBubbleUp:
                        raise
                    except Exception as exc:
                        raise ValueError("CANDIDATE_GENERATION_FAILED") from exc
                receipt = {
                    "input_hash": signature,
                    "batch": batch.model_dump(mode="json"),
                }
                if persist is not None:
                    persist(receipt)
            return {"batch": batch.model_dump(mode="json")}

        def validate(state):
            batch = CandidateBatch.model_validate(state["batch"])
            if value.request.execution_not_after <= self.clock():
                raise ValueError("EXECUTION_EXPIRED")
            ids = [c.candidate_id for c in batch.candidates]
            if len(ids) != len(set(ids)):
                raise ValueError("DUPLICATE_CANDIDATE")
            accepted, issues = [], []
            for candidate in batch.candidates:
                if candidate.mode != mode:
                    raise ValueError("CANDIDATE_MODE_MISMATCH")
                checks = {}
                preliminary = [
                    problem
                    for problem in candidate_issues(
                        candidate,
                        value,
                        context,
                        sources=sources,
                        checks={},
                        now=self.clock(),
                    )
                    if problem.code != "PREPARATION_CHECK_REQUIRED"
                ]
                if preliminary:
                    issues.extend(preliminary)
                    continue
                if self.preparation_port is not None:
                    try:
                        check = PreparationCheck.model_validate(
                            self.preparation_port(
                                candidate.model_dump(mode="json"), value, context
                            )
                        )
                        checks[check.candidate_hash] = check
                    except GraphBubbleUp:
                        raise
                    except Exception:  # noqa: BLE001 -- 适配端口异常不得伪装核验通过。
                        issues.append(
                            Issue(
                                code="PREPARATION_PORT_FAILED",
                                message="制作核验端口失败",
                                field=candidate.candidate_id,
                                severity="hard",
                            )
                        )
                        continue
                problems = candidate_issues(
                    candidate,
                    value,
                    context,
                    sources=sources,
                    checks=checks,
                    now=self.clock(),
                )
                issues.extend(problems)
                if not problems:
                    accepted.append(candidate)
            if value.request.execution_not_after <= self.clock():
                raise ValueError("EXECUTION_EXPIRED")
            accepted = rank_candidates(
                accepted, value, context, policy=self.policy, now=self.clock()
            )
            evidence = ReviewEvidence(
                input_hash=digest(value.model_dump(mode="json")),
                task_id=value.request.task_id,
                context_id=context.context_id,
                input_version=value.scope.input_version,
                planner_invocation_id=value.request.invocation_id,
                context_hash=digest(context.model_dump(mode="json")),
                candidates=accepted,
                sources=sources,
                generation_id=signature,
            )
            result = ExtensionResult(
                reply="已生成图内草稿，仍须规则与独立复核及用户审阅。"
                if accepted
                else "当前没有可执行方案，请核对缺项，或明确调整食材和制作条件。",
                candidates=accepted,
                issues=issues[:100],
                evidence=evidence,
                recommended_candidate_id=accepted[0].candidate_id if accepted else None,
            )
            return {"output": result.model_dump(mode="json")}

        graph = StateGraph(State)
        graph.add_node("generate", generate)
        graph.add_node("hard_validate_and_rank", validate)
        graph.add_edge(START, "generate")
        graph.add_edge("generate", "hard_validate_and_rank")
        graph.add_edge("hard_validate_and_rank", END)
        output = graph.compile().invoke({})
        return ExtensionResult.model_validate(output["output"]), receipt


class MealPlanningWorkflow:
    """保留旧 new，按原因扩展；调用方持久化返回的 ledger/receipt。"""

    def __init__(self, extension, *, web=None):
        self.extension, self.web = extension, web

    def run(
        self,
        value,
        context,
        found,
        *,
        mode="new",
        innovation=False,
        local_status="complete",
        ledger=None,
        receipt=None,
        persist_generation=None,
    ):
        from fridge_agents.planning.meal import RecipeSource
        from fridge_agents.planning.models import RecipeContent
        from fridge_agents.planning.web_recipes import WebEvidenceBatch, WebLedger

        if mode not in {"new", "reheat", "remix"} or not isinstance(innovation, bool):
            raise ValueError("MEAL_MODE_OR_INTENT_INVALID")
        if local_status not in {"complete", "coverage_insufficient", "unavailable"}:
            raise ValueError("LOCAL_STATUS_INVALID")
        planner = MealPlanner(clock=self.extension.clock, policy=self.extension.policy)
        required = planner.check_requirements(value, context)
        result = {
            "conventional": None,
            "extension": None,
            "web": None,
            "ledger": ledger,
            "generation_receipt": receipt,
        }
        if required is not None:
            result["conventional"] = required.model_dump(mode="json")
            return result
        conventional = (
            planner(value, context, found)
            if mode == "new" and local_status != "unavailable"
            else None
        )
        if conventional is not None:
            result["conventional"] = conventional.model_dump(mode="json")
            candidate_only_gaps = conventional.missing_fields and all(
                field.startswith(("recipe_facts:", "portion_conversion:", "quantity:"))
                for field in conventional.missing_fields
            )
            if conventional.error or (
                conventional.missing_fields and not (innovation and candidate_only_gaps)
            ):
                return result
            if (
                conventional.proposal is not None
                and not innovation
                and local_status != "coverage_insufficient"
            ):
                return result
        if mode in {"reheat", "remix"}:
            lots = [lot for lot in context.inventory if lot.category == "leftover"]
            if not lots:
                result["extension"] = ExtensionResult(
                    issues=[
                        Issue(
                            code="LEFTOVER_LOT_REQUIRED",
                            message="缺少授权熟菜批次",
                            severity="missing",
                        )
                    ]
                ).model_dump(mode="json")
                return result
            # 搜索不能替代所有可用熟菜都缺失的②事实。
            problems = [
                leftover_issues(
                    lot,
                    planner.conditions(value).leftover_evidence.get(lot.lot_id),
                    mode=mode,
                    value=value,
                    context=context,
                    now=self.extension.clock(),
                )
                for lot in lots
            ]
            if all(problems):
                result["extension"] = ExtensionResult(
                    issues=[problem for group in problems for problem in group][:100]
                ).model_dump(mode="json")
                return result
        trigger = (
            "explicit_innovation"
            if innovation
            else "coverage_insufficient"
            if local_status == "coverage_insufficient"
            or (
                local_status == "complete"
                and (
                    not found.items
                    or (
                        conventional is not None
                        and conventional.proposal is None
                        and not conventional.missing_fields
                        and not conventional.error
                    )
                )
            )
            else "not_requested"
        )
        sources = []
        for candidate in found.items[:10]:
            recipe = RecipeContent.model_validate(candidate.recipe)
            source = RecipeSource.model_validate(candidate.source)
            content = recipe.name + "\n" + "\n".join(recipe.step)
            sources.append(
                RecipeSnapshot(
                    source_id=candidate.recipe_id,
                    url=source.url,
                    content=content,
                    content_hash=digest(content),
                    retrieved_at=source.fetched_at,
                    origin_version=source.content_hash,
                )
            )
        if self.web is not None:
            if ledger is None:
                raise ValueError("WEB_TASK_LEDGER_REQUIRED")
            web, ledger = self.web.expand(value, context, ledger, trigger=trigger)
        else:
            web = WebEvidenceBatch(
                status="disabled" if trigger != "not_requested" else "not_requested"
            )
            ledger = (
                WebLedger.model_validate(ledger).model_dump(mode="json")
                if ledger
                else None
            )
        result.update(web=web.model_dump(mode="json"), ledger=ledger)
        sources.extend(web.sources)
        if len({source.source_id for source in sources}) != len(sources):
            raise ValueError("DUPLICATE_SOURCE_ID")
        if local_status == "unavailable" and not innovation and not sources:
            return result
        generated, receipt = self.extension.plan(
            value,
            context,
            mode=mode,
            sources=sources,
            receipt=receipt,
            persist=persist_generation,
        )
        result.update(
            extension=generated.model_dump(mode="json"), generation_receipt=receipt
        )
        return result
