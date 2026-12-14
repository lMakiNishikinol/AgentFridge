"""C 的③④和复核验收：全部固定资料/模型替身，不产生外部请求。"""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from fridge_agents.orchestration.meal import (
    MealInput,
    MealServices,
    RecipeSearchData,
    RetrievalPlan,
    RunScope,
    ScopedRead,
    build_meal_graph,
)
from fridge_agents.orchestration.review import (
    ReviewInput,
    ReviewServices,
    RuleVerdict,
    SavedDraft,
    build_review_graph,
)
from fridge_agents.planning.health import HealthHandler
from fridge_agents.planning.meal import MealPlanner, parse_amount
from fridge_agents.planning.models import (
    HealthExtraction,
    RankingPolicy,
    ReviewAssessment,
)
from fridge_agents.planning.reviewer import IndependentReviewer
from fridge_bridge.business import ContextResult, HealthChanges, proposal_hash
from fridge_bridge.runtime import PlannerRequest, ReviewerRequest

NOW = datetime(2026, 11, 24, 12, tzinfo=UTC)


@pytest.fixture
def c_request():
    return PlannerRequest(
        request_id="request-c",
        task_id="task-c",
        invocation_id="planner-c",
        context_id="context-c",
        checkpoint_id="checkpoint-c",
        agent="main",
        route_id="0123abcd",
        thread_id="thread-c",
        query="两人晚饭",
        execution_not_after=NOW + timedelta(hours=1),
        reply_deadline_at=NOW + timedelta(hours=2),
    )


@pytest.fixture
def c_context():
    return ContextResult.model_validate(
        {
            "context_id": "context-c",
            "versions": {"inventory_version": 3, "profile_version": 2},
            "inventory": [
                {
                    "lot_id": "egg-1",
                    "name": "鸡蛋",
                    "quantity": "2",
                    "unit": "个",
                    "category": "fresh",
                    "expires_at": NOW + timedelta(days=1),
                },
                {
                    "lot_id": "tomato-1",
                    "name": "番茄",
                    "quantity": "500",
                    "unit": "g",
                    "category": "fresh",
                },
            ],
            "profile": {"explicit": None, "inferred": []},
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )


@pytest.fixture
def c_found():
    return RecipeSearchData.model_validate(
        {
            "items": [
                {
                    "recipe_id": "recipe-egg",
                    "score": 0.6,
                    "recipe": {
                        "name": "番茄炒蛋",
                        "cuisine": None,
                        "materials": [
                            {"name": "鸡蛋", "amount": "2 个"},
                            {"name": "番茄", "amount": "300 g"},
                        ],
                        "step": ["番茄切块，鸡蛋打散。", "炒熟后装盘。"],
                        "preference": ["mild"],
                    },
                    "source": {
                        "site": "howtocook",
                        "url": "https://example.org/recipe",
                        "fetched_at": NOW.isoformat(),
                        "content_hash": "a" * 64,
                    },
                }
            ],
            "embedding_model": "fixture",
            "embedding_profile": "fixture-v1",
        }
    )


@pytest.fixture
def c_input(c_request):
    return MealInput(
        request=c_request,
        scope=RunScope(
            household_id="home-c", task_id=c_request.task_id, input_version=1
        ),
        retrieval=RetrievalPlan(mode="dependent"),
        conditions={
            "c_planning": {
                "people": 2,
                "available_equipment": ["炒锅"],
                "recipe_facts": {
                    "recipe-egg": {
                        "required_equipment": ["炒锅"],
                        "minutes": 15,
                        "servings": 2,
                    }
                },
            }
        },
    )


def planner():
    return MealPlanner(clock=lambda: NOW)


def change_input(value, **changes):
    raw = value.model_dump(mode="json")
    raw["conditions"]["c_planning"].update(changes)
    return MealInput.model_validate(raw)


def test_named_dish_has_primary_query_weight(c_input, c_context):
    value = change_input(c_input, dishes=["番茄炒蛋"])
    query = planner().build_query(value, c_context)
    assert query.startswith("目标菜名：番茄炒蛋；")
    assert value.request.query not in query


def health_model(extraction):
    def model(schema, prompt, data):
        assert schema is HealthExtraction
        assert "context_id" not in data and "invocation_id" not in data
        return schema.model_validate(extraction)

    return model


def test_health_explicit_and_temporary_are_separate(c_request, c_context):
    request = c_request.model_copy(update={"query": "今晚不吃鸡蛋，以后偏好少盐。"})
    handler = HealthHandler(
        health_model(
            {
                "changes": {"preferences": ["少盐"]},
                "field_quotes": {"preferences": "以后偏好少盐"},
                "field_actions": {"preferences": "set"},
                "field_scopes": {"preferences": "family"},
                "field_certainty": {"preferences": "certain"},
                "current_excluded_foods": ["鸡蛋"],
                "current_quote": "今晚不吃鸡蛋",
            }
        ),
        clock=lambda: NOW,
    )
    state = handler.plan(request, c_context)
    proposal = state["result"].proposal
    assert proposal.payload.changes.model_dump() == {"preferences": ["少盐"]}
    assert proposal.payload.requires_user_confirmation is True
    assert proposal.expected_versions.profile_version == 2
    assert proposal.payload.source_text == request.query
    assert state["current_conditions"]["excluded_foods"] == ["鸡蛋"]
    assert c_context.profile.explicit is None


def test_health_explicit_clear(c_request, c_context):
    request = c_request.model_copy(update={"query": "请清空长期忌口。"})
    result = HealthHandler(
        health_model(
            {
                "changes": {"excluded_foods": []},
                "field_quotes": {"excluded_foods": request.query},
                "field_actions": {"excluded_foods": "clear"},
                "field_scopes": {"excluded_foods": "family"},
                "field_certainty": {"excluded_foods": "certain"},
                "clear_fields": ["excluded_foods"],
            }
        ),
        clock=lambda: NOW,
    )(request, c_context)
    assert result.proposal.payload.changes.model_dump() == {"excluded_foods": []}


def test_health_defaults_stay_unknown(c_request, c_context):
    result = HealthHandler(health_model({}), clock=lambda: NOW)(c_request, c_context)
    assert result.proposal is None and result.error is None
    assert "未知" in result.reply


@pytest.mark.parametrize(
    "extraction",
    [
        {
            "changes": {"energy_kcal_target": "1800"},
            "field_quotes": {"energy_kcal_target": "两人晚饭"},
        },
        {
            "changes": {"preferences": ["少盐"]},
            "field_quotes": {"preferences": "编造的原话"},
        },
        {
            "changes": {"excluded_foods": []},
            "field_quotes": {"excluded_foods": "两人晚饭"},
        },
        {
            "changes": {"preferences": ["低糖"]},
            "field_quotes": {"preferences": "两人晚饭"},
        },
        {"current_excluded_foods": ["鸡蛋"]},
    ],
)
def test_health_rejects_unsupported_evidence(c_request, c_context, extraction):
    result = HealthHandler(health_model(extraction), clock=lambda: NOW)(
        c_request, c_context
    )
    assert result.proposal is None and result.error.code == "HEALTH_EVIDENCE_INVALID"


def test_health_correction_without_reference_asks(c_request, c_context):
    result = HealthHandler(
        health_model(
            {"missing_fields": ["inference_ref"], "question": "请明确要纠正哪条推测。"}
        ),
        clock=lambda: NOW,
    )(c_request, c_context)
    assert result.proposal is None and result.missing_fields == ["inference_ref"]


def test_health_model_failure_does_not_succeed(c_request, c_context):
    def broken(*args):
        raise RuntimeError("private upstream detail")

    result = HealthHandler(broken, clock=lambda: NOW)(c_request, c_context)
    assert result.error.code == "HEALTH_EXTRACTION_FAILED"
    assert "private" not in result.model_dump_json()


def test_health_expired_stops_before_model(c_request, c_context):
    request = c_request.model_copy(update={"execution_not_after": NOW})
    result = HealthHandler(lambda *a: pytest.fail("expired call"), clock=lambda: NOW)(
        request, c_context
    )
    assert result.error.code == "EXECUTION_EXPIRED"


@pytest.mark.parametrize("mode", ["parallel", "dependent"])
def test_meal_integrates_existing_graph(mode, c_input, c_context, c_found):
    actual = planner()
    value = c_input.model_copy(
        update={
            "retrieval": RetrievalPlan(
                mode=mode, query="番茄炒蛋" if mode == "parallel" else None
            )
        }
    )
    graph = build_meal_graph(
        MealServices(
            read_context=lambda v: ScopedRead(scope=v.scope, data=c_context),
            search=lambda v, query: ScopedRead(scope=v.scope, data=c_found),
            build_query=actual.build_query,
            meal_handler=actual,
            check_requirements=actual.check_requirements,
        )
    ).compile()
    result = graph.invoke({"input": value})["result"]
    option = result.proposal.payload.options[0]
    assert [item.lot_id for item in option.ingredients] == ["egg-1", "tomato-1"]
    assert option.steps == c_found.items[0].recipe["step"]
    assert option.source_refs == ["recipe-egg"]
    assert result.proposal.expected_versions == c_context.versions


@pytest.mark.parametrize("field", ["people", "available_equipment"])
def test_meal_missing_conditions_asks(c_input, c_context, c_found, field):
    result = planner()(change_input(c_input, **{field: None}), c_context, c_found)
    assert field in result.missing_fields and result.proposal is None


@pytest.mark.parametrize(
    "condition",
    [
        {"excluded_foods": ["鸡蛋"]},
        {"available_equipment": ["蒸锅"]},
        {"max_minutes": 5},
    ],
)
def test_meal_hard_constraints_cannot_be_relaxed(
    c_input, c_context, c_found, condition
):
    result = planner()(change_input(c_input, **condition), c_context, c_found)
    assert result.proposal is None and not result.missing_fields


def test_meal_explicit_profile_overrides_preferences(c_input, c_context, c_found):
    context = deepcopy(c_context)
    context.profile.explicit = HealthChanges(excluded_foods=["鸡蛋"])
    assert planner()(c_input, context, c_found).proposal is None


def test_meal_shopping_is_separate(c_input, c_context, c_found):
    context = deepcopy(c_context)
    context.inventory[0].quantity = "1"
    option = planner()(
        change_input(c_input, allow_shopping=True), context, c_found
    ).proposal.payload.options[0]
    assert option.ingredients[0].quantity == "1"
    assert option.additional_ingredients[0].quantity == "1"
    assert option.additional_ingredients[0].lot_id is None


def test_meal_unknown_quantity_is_not_zero(c_input, c_context, c_found):
    context = deepcopy(c_context)
    context.inventory[0].quantity = None
    result = planner()(change_input(c_input, allow_shopping=True), context, c_found)
    assert (
        result.proposal is None and "inventory_quantity:鸡蛋" in result.missing_fields
    )


def test_meal_expired_stock_excluded(c_input, c_context, c_found):
    context = deepcopy(c_context)
    context.inventory[0].expires_at = NOW
    assert planner()(c_input, context, c_found).proposal is None


def test_meal_uncertain_recipe_amount_keeps_option_with_unknown_quantity(
    c_input, c_context, c_found
):
    # 用量写成“适量”时保留候选，用量未知但不阻断；营养留空。
    found = deepcopy(c_found)
    found.items[0].recipe["materials"][0]["amount"] = "适量"
    result = planner()(c_input, c_context, found)
    assert result.missing_fields == []
    unknown = [
        item for item in result.proposal.payload.options[0].ingredients
        if item.quantity is None
    ]
    assert unknown


def test_meal_unknown_source_is_failure(c_input, c_context, c_found):
    found = deepcopy(c_found)
    found.items[0].source["content_hash"] = "invalid"
    assert planner()(c_input, c_context, found).error.code == "RECIPE_DATA_INVALID"


def test_meal_missing_recipe_facts_asks(c_input, c_context, c_found):
    # 检索侧没有结构化事实时按“未知”放行，由规划模型读步骤判断，不再整轮补问。
    result = planner()(change_input(c_input, recipe_facts={}), c_context, c_found)
    assert result.missing_fields == []
    assert result.proposal is not None and result.proposal.kind == "meal"


def test_meal_no_candidates_explains(c_input, c_context, c_found):
    c_found.items = []
    result = planner()(c_input, c_context, c_found)
    assert result.proposal is None and "没有" in result.reply


def test_six_seven_days_change_only_soft_rank(c_input, c_context, c_found):
    found = deepcopy(c_found)
    second = deepcopy(found.items[0])
    second.recipe_id = "recipe-later"
    second.score = 0.99
    found.items.append(second)
    facts = deepcopy(c_input.conditions["c_planning"]["recipe_facts"])
    facts["recipe-later"] = {
        "required_equipment": ["炒锅"],
        "minutes": 15,
        "servings": 2,
    }
    # 历史仅改变软排序，不能盖过用户明确偏好。
    facts["recipe-egg"]["minutes"] = 1
    for days, expected in [(6, "recipe-egg"), (7, "recipe-later")]:
        dates = [(NOW.date() - timedelta(days=n)).isoformat() for n in range(days)]
        value = change_input(
            c_input,
            recipe_facts=facts,
            preferences=[],
            history={
                "effective_dates": dates + [dates[0]],
                "preferred_recipe_ids": ["recipe-later"],
            },
        )
        result = MealPlanner(
            policy=RankingPolicy(immature_history_weight=0.01), clock=lambda: NOW
        )(value, c_context, found)
        assert result.proposal.payload.recommended_option_id == expected
        assert (
            planner()(
                change_input(value, excluded_foods=["鸡蛋"]), c_context, found
            ).proposal
            is None
        )


def review_values(c_input, c_context, c_found):
    proposal = planner()(c_input, c_context, c_found).proposal
    value = ReviewInput(request=c_input.request, scope=c_input.scope, proposal=proposal)
    saved = SavedDraft(
        result_ref="draft-c",
        expected_proposal_version=1,
        payload_hash=proposal_hash(proposal),
    )
    raw = c_input.request.model_dump(
        exclude={
            "agent",
            "route_id",
            "thread_id",
            "query",
            "reply_to_request_id",
            "invocation_id",
        }
    )
    reviewer = ReviewerRequest(
        **raw,
        invocation_id="reviewer-c",
        planner_invocation_id=c_input.request.invocation_id,
        **saved.model_dump(),
    )
    return value, saved, reviewer


def review_model(schema, prompt, data):
    assert schema is ReviewAssessment
    return ReviewAssessment(semantic_ok=True)


@pytest.mark.parametrize(
    "quoted,number,ok",
    [
        ("18000", "1800", False),
        ("1800.5", "1800", False),
        ("1800.0", "1800.0", True),
        ("1800", "1800", True),
        ("-1800", "1800", False),
    ],
)
def test_health_numeric_evidence_uses_complete_number(c_request, c_context, quoted, number, ok):
    query = f"以后每天热量目标{quoted}千卡"
    result = HealthHandler(
        health_model(
            {
                "changes": {"energy_kcal_target": "1800"},
                "field_quotes": {"energy_kcal_target": query},
                "field_actions": {"energy_kcal_target": "set"},
                "field_scopes": {"energy_kcal_target": "family"},
                "field_certainty": {"energy_kcal_target": "certain"},
                "numeric_evidence": {"energy_kcal_target": {"number": number, "unit": "千卡", "quote": query}},
            }
        ),
        clock=lambda: NOW,
    )(c_request.model_copy(update={"query": query}), c_context)
    assert (result.proposal is not None) is ok


@pytest.mark.parametrize("expired", [True, False])
def test_pantry_never_overrides_existing_lot(c_input, c_context, c_found, expired):
    if expired:
        c_context.inventory[0].expires_at = NOW - timedelta(seconds=1)
    else:
        c_context.inventory[0].quantity = None
    result = planner()(change_input(c_input, pantry=["鸡蛋"]), c_context, c_found)
    assert result.proposal is None
    if not expired:
        assert "inventory_quantity:鸡蛋" in result.missing_fields


def test_explicit_preference_wins_over_mature_history(c_input, c_context, c_found):
    second = deepcopy(c_found.items[0])
    second.recipe_id = "recipe-history"
    second.recipe["preference"] = ["重口"]
    c_found.items[0].recipe["preference"] = ["清淡"]
    c_found.items.append(second)
    facts = deepcopy(c_input.conditions["c_planning"]["recipe_facts"])
    facts[second.recipe_id] = deepcopy(facts["recipe-egg"])
    result = planner()(
        change_input(
            c_input,
            recipe_facts=facts,
            preferences=["清淡"],
            history={
                "effective_dates": [
                    (NOW.date() - timedelta(days=n)).isoformat() for n in range(10)
                ],
                "preferred_recipe_ids": [second.recipe_id],
            },
        ),
        c_context,
        c_found,
    )
    assert result.proposal.payload.recommended_option_id == "recipe-egg"


def test_review_rechecks_deadline_after_model(c_input, c_context, c_found):
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    current = [NOW]

    def delayed(*args):
        current[0] = reviewer.execution_not_after
        return ReviewAssessment(semantic_ok=True)

    verdict = IndependentReviewer(
        delayed,
        read_context=lambda _: c_context,
        meal_evidence=lambda _: (c_input, c_found),
        clock=lambda: current[0],
    )(value, saved, reviewer)
    assert not verdict.passed
    assert verdict.approved_option_ids == []


def test_review_does_not_send_history_or_unrelated_recipes(c_input, c_context, c_found):
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    calls = []

    def inspect(schema, prompt, data):
        calls.append(data)
        assert data["explicit_profile"] is None
        assert "history" not in data["conditions"]
        assert "recipe_facts" not in data["conditions"]
        assert data["recipe"] == c_found.items[0].recipe
        return ReviewAssessment(semantic_ok=True)

    verdict = IndependentReviewer(
        inspect,
        read_context=lambda _: c_context,
        meal_evidence=lambda _: (c_input, c_found),
        clock=lambda: NOW,
    )(value, saved, reviewer)
    assert verdict.passed and len(calls) == 1


def test_health_long_input_asks_without_model(c_request, c_context):
    result = HealthHandler(
        lambda *a: pytest.fail("oversized source called model"), clock=lambda: NOW
    )(c_request.model_copy(update={"query": "字" * 2001}), c_context)
    assert result.missing_fields == ["source_text_length"]


def test_inventory_index_parses_lots_once_per_request(
    c_input, c_context, c_found, monkeypatch
):
    import fridge_agents.planning.meal as module

    original, calls = module.parse_amount, []

    def measured(value):
        calls.append(value)
        return original(value)

    monkeypatch.setattr(module, "parse_amount", measured)
    facts = c_input.conditions["c_planning"]["recipe_facts"]
    for index in range(1, 10):
        candidate = deepcopy(c_found.items[0])
        candidate.recipe_id = f"recipe-{index}"
        c_found.items.append(candidate)
        facts[candidate.recipe_id] = deepcopy(facts["recipe-egg"])
    result = planner()(c_input, c_context, c_found)
    assert len(result.proposal.payload.options) == 10
    # 2 个批次一次解析 + 每个候选 2 个材料；候选增多不会重新解析库存。
    assert len(calls) == 2 + 10 * 2


def test_effective_inferences_need_current_profile_binding(c_input, c_context, c_found):
    inferred = {"key": "cooking_preference", "value": "清淡", "evidence_ids": ["e1"]}
    value = change_input(c_input, history={"effective_inferences": [inferred]})
    assert planner()(value, c_context, c_found).error.code == "INFERENCE_SCOPE_MISMATCH"


def test_reviewer_independently_rejects_numeric_substring(c_input, c_context, c_found):
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    request = c_input.request.model_copy(update={"query": "以后目标18000千卡"})
    from fridge_bridge.business import (
        HealthPayload,
        ProposalCreate,
        SourceRef,
        Versions,
    )

    proposal = ProposalCreate(
        kind="health",
        payload=HealthPayload(
            changes=HealthChanges(energy_kcal_target="1800"), source_text=request.query
        ),
        sources=[
            SourceRef(
                source_ref=request.request_id,
                kind="user",
                title="本轮原话",
                observed_at=NOW,
            )
        ],
        expected_versions=Versions(profile_version=2),
    )
    saved = saved.model_copy(update={"payload_hash": proposal_hash(proposal)})
    reviewer = reviewer.model_copy(update={"payload_hash": saved.payload_hash})
    value = value.model_copy(update={"request": request, "proposal": proposal})
    verdict = IndependentReviewer(
        lambda schema, prompt, data: ReviewAssessment.model_validate(
            {
                "semantic_ok": True,
                "evidence": [
                    {
                        "fact_id": "energy_kcal_target",
                        "field": "energy_kcal_target",
                        "action": "set",
                        "scope": "family",
                        "value": "1800",
                        "evidence_span": request.query,
                        "number": "1800",
                        "unit": "千卡",
                    }
                ],
            }
        ),
        read_context=lambda _: c_context,
        clock=lambda: NOW,
    )(value, saved, reviewer)
    assert not verdict.passed


def test_current_valid_inference_only_affects_soft_rank(c_input, c_context, c_found):
    from fridge_bridge.business import InferredUpdate

    inferred = InferredUpdate(
        key="cooking_preference", value="清蒸", evidence_ids=["e1", "e2"]
    )
    c_context.profile.inferred = [inferred]
    second = deepcopy(c_found.items[0])
    second.recipe_id = "steamed"
    second.recipe["preference"] = ["清蒸"]
    c_found.items.append(second)
    facts = deepcopy(c_input.conditions["c_planning"]["recipe_facts"])
    facts["steamed"] = deepcopy(facts["recipe-egg"])
    base = change_input(c_input, recipe_facts=facts)
    assert (
        planner()(base, c_context, c_found).proposal.payload.recommended_option_id
        == "recipe-egg"
    )
    value = change_input(
        base, history={"effective_inferences": [inferred.model_dump(mode="json")]}
    )
    assert (
        planner()(value, c_context, c_found).proposal.payload.recommended_option_id
        == "steamed"
    )
    assert (
        planner()(
            change_input(value, excluded_foods=["鸡蛋"]), c_context, c_found
        ).proposal
        is None
    )


def test_independent_review_and_graph_reach_pending_confirmation(
    c_input, c_context, c_found
):
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    callback = IndependentReviewer(
        review_model,
        read_context=lambda v: c_context,
        meal_evidence=lambda v: (c_input, c_found),
        clock=lambda: NOW,
    )
    recorded = []
    services = ReviewServices(
        save=lambda v, old: saved,
        validate=lambda v, s: RuleVerdict(
            **s.model_dump(), passed=True, eligible_option_ids=["recipe-egg"]
        ),
        review_identity=lambda v, s: reviewer,
        review=callback,
        record=lambda *args: recorded.append(args),
    )
    outcome = build_review_graph(services).compile().invoke({"input": value})["outcome"]
    assert outcome.ready and outcome.confirmable_option_ids == ["recipe-egg"]
    assert len(recorded) == 1
    # 保存/规则/记录全是内存替身，没有执行用户确认或数据库写入。


@pytest.mark.parametrize(
    "problem", ["identity", "hash", "version", "source", "steps", "expired"]
)
def test_review_blocks_invalid_evidence(c_input, c_context, c_found, problem):
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    if problem == "identity":
        reviewer = reviewer.model_copy(
            update={"invocation_id": value.request.invocation_id}
        )
    elif problem == "hash":
        reviewer = reviewer.model_copy(update={"payload_hash": "b" * 64})
    elif problem == "version":
        reviewer = reviewer.model_copy(update={"expected_proposal_version": 2})
    elif problem == "source":
        value.proposal.sources[0].version = "b" * 64
    elif problem == "steps":
        value.proposal.payload.options[0].steps = ["加入没有资料依据的花生。"]
    elif problem == "expired":
        c_context.inventory[0].expires_at = NOW
    # 内容改动后模拟同一新草稿的真实哈希，确认不是仅靠哈希拦截。
    if problem in {"source", "steps"}:
        saved.payload_hash = proposal_hash(value.proposal)
        reviewer.payload_hash = saved.payload_hash
    result = IndependentReviewer(
        review_model,
        read_context=lambda v: c_context,
        meal_evidence=lambda v: (c_input, c_found),
        clock=lambda: NOW,
    )(value, saved, reviewer)
    assert not result.passed and not result.approved_option_ids


def test_review_semantic_failure_blocks(c_input, c_context, c_found):
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    result = IndependentReviewer(
        lambda *a: ReviewAssessment(semantic_ok=False, issues=["来源不能支持该建议"]),
        read_context=lambda v: c_context,
        meal_evidence=lambda v: (c_input, c_found),
        clock=lambda: NOW,
    )(value, saved, reviewer)
    assert not result.passed and result.issues[0].code == "SEMANTIC_REJECTED"


@pytest.mark.parametrize(
    "raw", ["适量", "2-3 个", "约100g", "300 ml （能浮起来）", "0g"]
)
def test_ambiguous_amount_not_guessed(raw):
    assert parse_amount(raw) is None


def test_current_health_limit_applies_before_meal(
    c_request, c_context, c_found, c_input
):
    from fridge_agents.planning.turn import apply_current_conditions

    request = c_request.model_copy(update={"query": "今晚不吃鸡蛋，以后偏好少盐。"})
    value = c_input.model_copy(update={"request": request})
    state = HealthHandler(
        health_model(
            {
                "changes": {"preferences": ["少盐"]},
                "field_quotes": {"preferences": "以后偏好少盐"},
                "field_actions": {"preferences": "set"},
                "field_scopes": {"preferences": "family"},
                "field_certainty": {"preferences": "certain"},
                "current_excluded_foods": ["鸡蛋"],
                "current_quote": "今晚不吃鸡蛋",
            }
        ),
        clock=lambda: NOW,
    ).plan(request, c_context)
    updated = apply_current_conditions(value, state)
    assert planner()(updated, c_context, c_found).proposal is None
    assert "excluded_foods" not in state["result"].proposal.payload.changes.model_dump()
    assert "excluded_foods" not in c_input.conditions["c_planning"]
    wrong = deepcopy(state)
    wrong["request"] = request.model_copy(update={"request_id": "different-turn"})
    with pytest.raises(ValueError):
        apply_current_conditions(value, wrong)



def test_langchain_model_adapter_uses_structured_schema():
    from fridge_agents.planning.models import LangChainStructuredModel

    class FakeChatModel:
        def with_structured_output(self, schema):
            assert schema is HealthExtraction
            return self

        def invoke(self, messages):
            assert messages[0]["role"] == "system" and messages[1]["role"] == "user"
            return {}

    assert (
        LangChainStructuredModel(FakeChatModel())(
            HealthExtraction, "instruction", {"query": "example"}
        ).changes
        is None
    )


def test_duplicate_inventory_cannot_double_count(c_input, c_context, c_found):
    context = deepcopy(c_context)
    context.inventory.append(deepcopy(context.inventory[0]))
    assert planner()(c_input, context, c_found).error.code == "DUPLICATE_LOT"


def test_repeated_material_cannot_reuse_stock(c_input, c_context, c_found):
    found = deepcopy(c_found)
    found.items[0].recipe["materials"].append({"name": "鸡蛋", "amount": "2 个"})
    assert planner()(c_input, c_context, found).proposal is None


def test_meal_preserves_rerank_order_when_soft_scores_tie(c_input, c_context, c_found):
    found = deepcopy(c_found)
    second = deepcopy(found.items[0])
    second.recipe_id = "recipe-second"
    second.score = 0.99
    found.items.append(second)
    facts = deepcopy(c_input.conditions["c_planning"]["recipe_facts"])
    facts[second.recipe_id] = facts["recipe-egg"]
    result = planner()(change_input(c_input, recipe_facts=facts), c_context, found)
    assert result.proposal.payload.recommended_option_id == "recipe-egg"


def test_review_can_approve_only_supported_option(c_input, c_context, c_found):
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    bad = deepcopy(value.proposal.payload.options[0])
    bad.option_id = "fabricated-option"
    value.proposal.payload.options.append(bad)
    saved.payload_hash = proposal_hash(value.proposal)
    reviewer.payload_hash = saved.payload_hash
    result = IndependentReviewer(
        review_model,
        read_context=lambda v: c_context,
        meal_evidence=lambda v: (c_input, c_found),
        clock=lambda: NOW,
    )(value, saved, reviewer)
    assert result.passed and result.approved_option_ids == ["recipe-egg"]
    assert result.issues[0].field == "fabricated-option"


def test_deploy_reviewer_uses_payload_option_indexes(c_input, c_context, c_found):
    """部署适配器按候选索引写 Issue.field：多候选部分不合格时 T05 记录也合法。"""
    from fridge_bridge.business import ReviewRecord

    from fridge_agents.deploy.review_adapter import ProposalReviewer

    value, saved, reviewer = review_values(c_input, c_context, c_found)
    # 部署适配器要求提案来源在本轮上下文证据里，按真实检索回执补上。
    context = deepcopy(c_context)
    context.evidence = [deepcopy(source) for source in value.proposal.sources]
    bad = deepcopy(value.proposal.payload.options[0])
    bad.option_id = "fabricated-option"
    value.proposal.payload.options.append(bad)
    saved.payload_hash = proposal_hash(value.proposal)
    reviewer.payload_hash = saved.payload_hash
    verdict = ProposalReviewer(
        semantic=review_model,
        read_context=lambda v: context,
        meal_evidence=lambda v: (c_input, c_found),
        health_reviewer=lambda *a: pytest.fail("④ 复核不应进入③处理器"),
        clock=lambda: NOW,
    )(value, saved, reviewer)
    assert verdict.passed and verdict.approved_option_ids == ["recipe-egg"]
    hard = [item for item in verdict.issues if item.severity in {"hard", "missing"}]
    assert [item.field for item in hard] == ["payload.options.1.option_id"]
    # 契约要求通过复核里的阻塞项都以 payload.options. 开头；这里必须不抛 ValueError。
    record = ReviewRecord(
        result_ref=saved.result_ref,
        expected_proposal_version=saved.expected_proposal_version,
        payload_hash=saved.payload_hash,
        approved_option_ids=verdict.approved_option_ids or None,
        semantic_ok=verdict.passed,
        issues=verdict.issues,
    )
    assert record.approved_option_ids == ["recipe-egg"]


def test_review_rejects_recommended_option_that_failed_verification(
    c_input, c_context, c_found
):
    """推荐项被逐选项复核拒绝时不得仍以 passed=True 推荐出去。"""
    value, saved, reviewer = review_values(c_input, c_context, c_found)
    bad = deepcopy(value.proposal.payload.options[0])
    bad.option_id = "fabricated-option"
    value.proposal.payload.options.append(bad)
    value.proposal.payload.recommended_option_id = "fabricated-option"
    saved.payload_hash = proposal_hash(value.proposal)
    reviewer.payload_hash = saved.payload_hash
    result = IndependentReviewer(
        review_model,
        read_context=lambda v: c_context,
        meal_evidence=lambda v: (c_input, c_found),
        clock=lambda: NOW,
    )(value, saved, reviewer)
    assert result.approved_option_ids == ["recipe-egg"]
    assert result.passed is False
    assert any(item.code == "REVIEW_RECOMMENDATION_REJECTED" for item in result.issues)


def test_health_temporary_hallucination_is_rejected(c_request, c_context):
    request = c_request.model_copy(update={"query": "今晚吃鸡蛋。"})
    result = HealthHandler(
        health_model(
            {"current_excluded_foods": ["番茄"], "current_quote": "今晚吃鸡蛋"}
        ),
        clock=lambda: NOW,
    )(request, c_context)
    assert result.error.code == "HEALTH_EVIDENCE_INVALID"
