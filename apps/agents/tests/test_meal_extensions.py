"""④新模式/来源/独立复核离线验收；全部提供方为明确的替身。"""

from copy import deepcopy
from datetime import timedelta

import pytest
from fridge_agents.orchestration.review import RuleVerdict, SavedDraft
from fridge_agents.planning.generated_review import (
    GeneratedMealReviewer,
    RevisionAssessment,
    review_generated,
)
from fridge_agents.planning.meal import MealPlanner
from fridge_agents.planning.meal_evidence import (
    CandidateBatch,
    CandidateDraft,
    LeftoverEvidence,
    PreparationCheck,
    RecipeSnapshot,
)
from fridge_agents.planning.meal_extensions import (
    MealExtensionPlanner,
    MealPlanningWorkflow,
    candidate_issues,
)
from fridge_bridge.business import Ingredient
from fridge_bridge.contracts import digest
from fridge_bridge.runtime import ReviewerRequest
from test_c_planning import NOW

pytest_plugins = ["test_c_planning"]


def candidate(**updates):
    raw = {
        "candidate_id": "draft",
        "mode": "new",
        "experimental": True,
        "title": "番茄炒蛋",
        "ingredients": [
            {"lot_id": "egg-1", "name": "鸡蛋", "quantity": "2", "unit": "个"},
            {"lot_id": "tomato-1", "name": "番茄", "quantity": "300", "unit": "g"},
        ],
        "steps": [{"text": "按已核验工序制作。", "origin": "model"}],
        "required_equipment": ["炒锅"],
        "minutes": 15,
        "servings": 2,
        "rationale": "固定生成替身，不是实际制作安全结论",
    }
    raw.update(updates)
    return CandidateDraft.model_validate(raw)


def check(draft, value, context, **updates):
    raw = {
        "candidate_hash": digest(draft.model_dump(mode="json")),
        "context_hash": digest(context.model_dump(mode="json")),
        "input_version": value.scope.input_version,
        "reference_id": "preparation-fixture",
        "assessed_at": NOW,
        "valid_until": NOW + timedelta(hours=1),
        "status": "applicable",
    }
    raw.update(updates)
    return PreparationCheck.model_validate(raw)


def planner(batch, *, port=True, clock=lambda: NOW):
    return MealExtensionPlanner(
        lambda schema, prompt, data: CandidateBatch(candidates=batch),
        preparation_port=(
            lambda raw, v, c: check(CandidateDraft.model_validate(raw), v, c)
        )
        if port
        else None,
        clock=clock,
    )


def problems(draft, value, context, *, sources=(), verification=True):
    checks = (
        {digest(draft.model_dump(mode="json")): check(draft, value, context)}
        if verification
        else {}
    )
    return {
        issue.code
        for issue in candidate_issues(
            draft, value, context, sources=sources, checks=checks, now=NOW
        )
    }


def leftovers(value, context, mode="remix", **updates):
    lot = context.inventory[0]
    lot.name, lot.quantity, lot.unit, lot.category = "熟饭", "200", "g", "leftover"
    raw = {
        "lot_id": lot.lot_id,
        "context_id": context.context_id,
        "input_version": value.scope.input_version,
        "inventory_version": context.versions.inventory_version,
        "lot_hash": digest(lot.model_dump(mode="json")),
        "decision": "conditional_storage",
        "applicable_modes": [mode],
        "components": ["米饭"],
        "cooked_at": NOW - timedelta(hours=2),
        "storage_started_at": NOW - timedelta(hours=1),
        "assessed_at": NOW,
        "valid_until": NOW + timedelta(hours=1),
        "reference_id": "B-fixture",
    }
    raw.update(updates)
    value.conditions["c_planning"]["leftover_evidence"] = {
        lot.lot_id: LeftoverEvidence.model_validate(raw).model_dump(mode="json")
    }
    return candidate(
        mode=mode,
        ingredients=[
            {"lot_id": lot.lot_id, "name": lot.name, "quantity": "100", "unit": "g"}
        ],
        title="熟饭复热" if mode == "reheat" else "熟饭改造",
    )


@pytest.mark.parametrize("mode", ["new", "reheat", "remix"])
def test_every_leftover_path_requires_current_B_evidence(c_input, c_context, mode):
    draft = leftovers(c_input, c_context, mode)
    assert problems(draft, c_input, c_context) == set()
    c_input.conditions["c_planning"]["leftover_evidence"] = {}
    assert "LEFTOVER_ASSESSMENT_REQUIRED" in problems(draft, c_input, c_context)


@pytest.mark.parametrize(
    "updates,expected",
    [
        ({"decision": "do_not_store"}, "LEFTOVER_REJECTED"),
        ({"decision": "needs_input"}, "LEFTOVER_FACTS_REQUIRED"),
        ({"components": None}, "LEFTOVER_APPLICABILITY_REQUIRED"),
        ({"cooked_at": None}, "LEFTOVER_APPLICABILITY_REQUIRED"),
        ({"applicable_modes": []}, "LEFTOVER_APPLICABILITY_REQUIRED"),
        ({"input_version": 2}, "LEFTOVER_BINDING_INVALID"),
        ({"lot_hash": "0" * 64}, "LEFTOVER_BINDING_INVALID"),
        ({"valid_until": NOW}, "LEFTOVER_ASSESSMENT_EXPIRED"),
        ({"cooked_at": NOW + timedelta(minutes=1)}, "LEFTOVER_HISTORY_INVALID"),
    ],
)
def test_leftover_failures(c_input, c_context, updates, expected):
    draft = leftovers(c_input, c_context, **updates)
    assert expected in problems(draft, c_input, c_context)


def test_leftover_components_restrictions_and_no_double_allocation(c_input, c_context):
    draft = leftovers(c_input, c_context, components=["鸡蛋", "米饭"])
    c_input.conditions["c_planning"]["excluded_foods"] = ["鸡蛋"]
    assert "LEFTOVER_COMPONENT_EXCLUDED" in problems(draft, c_input, c_context)
    draft.ingredients.append(deepcopy(draft.ingredients[0]))
    assert "LEFTOVER_DUPLICATED" in problems(draft, c_input, c_context)
    draft.ingredients[0].quantity = "201"
    assert "LOT_OVERALLOCATED" in problems(draft, c_input, c_context)


def test_reheat_preserves_original_history_and_cannot_reset_storage(c_input, c_context):
    draft = leftovers(c_input, c_context, "reheat")
    before = deepcopy(c_input.conditions)
    output, _ = planner([draft]).plan(c_input, c_context, mode="reheat")
    assert output.candidates[0].mode == "reheat" and c_input.conditions == before
    with pytest.raises(ValueError):
        CandidateDraft.model_validate(
            {**draft.model_dump(mode="json"), "storage_started_at": NOW}
        )


def test_reheat_cannot_hide_added_fresh_ingredients_in_inventory_list(
    c_input, c_context
):
    draft = leftovers(c_input, c_context, "reheat")
    draft.ingredients.append(
        Ingredient(lot_id="tomato-1", name="番茄", quantity="100", unit="g")
    )
    assert "REHEAT_CANNOT_ADD_MATERIALS" in problems(draft, c_input, c_context)


def test_new_legacy_path_cannot_bypass_leftover_check(c_input, c_context, c_found):
    c_context.inventory[0].category = "leftover"
    output = MealPlanner(clock=lambda: NOW)(c_input, c_context, c_found)
    assert (
        output.proposal is None
        and "LEFTOVER_ASSESSMENT_REQUIRED" in output.missing_fields
    )


@pytest.mark.parametrize(
    "change,expected",
    [
        ({"servings": 3}, "PORTION_CONVERSION_REQUIRED"),
        ({"required_equipment": ["烤箱"]}, "EQUIPMENT_UNAVAILABLE"),
        ({"unknown_fields": ["保存史"]}, "CANDIDATE_FACTS_REQUIRED"),
    ],
)
def test_hard_requirements(c_input, c_context, change, expected):
    assert expected in problems(candidate(**change), c_input, c_context)


def test_quantities_pantry_and_shopping_cannot_fake_inventory(c_input, c_context):
    draft = candidate()
    draft.ingredients[0].quantity = "3"
    assert "LOT_OVERALLOCATED" in problems(draft, c_input, c_context)
    draft.ingredients[0].lot_id = None
    c_input.conditions["c_planning"]["pantry"] = ["鸡蛋"]
    assert "UNBOUND_INGREDIENT" in problems(draft, c_input, c_context)
    draft.additional_ingredients = [Ingredient(name="油", quantity="1", unit="ml")]
    assert "SHOPPING_NOT_AUTHORIZED" in problems(draft, c_input, c_context)


def test_sources_require_actual_content_and_generated_steps_are_marked(
    c_input, c_context
):
    content = "原料煮熟后盛出。"
    source = RecipeSnapshot(
        source_id="source",
        url="https://recipes.example/a",
        content=content,
        content_hash=digest(content),
        retrieved_at=NOW,
    )
    draft = candidate(
        experimental=False,
        steps=[
            {
                "text": content,
                "origin": "source",
                "source_id": "source",
                "quote": content,
            }
        ],
    )
    assert not problems(draft, c_input, c_context, sources=[source])
    assert "STEP_SOURCE_INVALID" in problems(draft, c_input, c_context)
    with pytest.raises(ValueError):
        candidate(experimental=False)
    with pytest.raises(ValueError):
        RecipeSnapshot.model_validate(
            {**source.model_dump(mode="json"), "content": "tampered"}
        )


def test_exploration_without_complete_recipe_needs_independent_preparation(
    c_input, c_context
):
    output, receipt = planner([candidate()]).plan(c_input, c_context, mode="new")
    assert output.candidates and output.candidates[0].experimental
    assert not output.public_payload_ready and receipt["input_hash"]
    output, _ = planner([candidate()], port=False).plan(c_input, c_context, mode="new")
    assert (
        not output.candidates and output.issues[0].code == "PREPARATION_CHECK_REQUIRED"
    )


def test_unsafe_leftover_never_reaches_preparation_port(c_input, c_context):
    draft = leftovers(c_input, c_context, decision="do_not_store")
    service = MealExtensionPlanner(
        lambda *args: CandidateBatch(candidates=[draft]),
        preparation_port=lambda *args: pytest.fail("unsafe candidate reached port"),
        clock=lambda: NOW,
    )
    output, _ = service.plan(c_input, c_context, mode="remix")
    assert not output.candidates


def test_generation_replay_and_changed_input(c_input, c_context):
    output, receipt = planner([candidate()]).plan(c_input, c_context, mode="new")
    service = MealExtensionPlanner(
        lambda *args: pytest.fail("duplicate model request"),
        preparation_port=lambda raw, v, c: check(
            CandidateDraft.model_validate(raw), v, c
        ),
        clock=lambda: NOW,
    )
    repeated, _ = service.plan(c_input, c_context, mode="new", receipt=receipt)
    assert repeated == output
    c_input.conditions["c_planning"]["people"] = 3
    with pytest.raises(ValueError, match="RECEIPT_MISMATCH"):
        service.plan(c_input, c_context, mode="new", receipt=receipt)


def review_bindings(value, result, version=1):
    saved = SavedDraft(
        result_ref="generated-draft",
        expected_proposal_version=version,
        payload_hash=digest(result.model_dump(mode="json")),
    )
    rules = RuleVerdict(
        **saved.model_dump(),
        passed=True,
        eligible_option_ids=[c.candidate_id for c in result.candidates],
    )
    raw = value.request.model_dump(
        exclude={
            "agent",
            "route_id",
            "thread_id",
            "query",
            "reply_to_request_id",
            "invocation_id",
        }
    )
    identity = ReviewerRequest(
        **raw,
        invocation_id=f"review-{version}",
        planner_invocation_id=value.request.invocation_id,
        **saved.model_dump(),
    )
    return saved, rules, identity


def reviewer(value, context, result, model=None):
    return GeneratedMealReviewer(
        model or (lambda *args: RevisionAssessment(semantic_ok=True)),
        read_context=lambda _: context,
        read_evidence=lambda *args: result.evidence,
        read_checks=lambda *args: {
            digest(c.model_dump(mode="json")): check(c, value, context)
            for c in result.candidates
        },
        clock=lambda: NOW,
    )


def test_generated_review_accepts_remix_without_old_planner_equality(
    c_input, c_context
):
    draft = leftovers(c_input, c_context)
    result, _ = planner([draft]).plan(c_input, c_context, mode="remix")
    saved, rules, identity = review_bindings(c_input, result)
    verdict = reviewer(c_input, c_context, result)(
        c_input, result, saved, rules, identity
    )
    assert verdict.passed and verdict.approved_option_ids == [draft.candidate_id]


@pytest.mark.parametrize(
    "fault",
    [
        "identity",
        "hash",
        "version",
        "context",
        "input",
        "snapshot",
        "eligible",
        "steps",
    ],
)
def test_review_tampering_rejected(c_input, c_context, fault):
    result, _ = planner([candidate()]).plan(c_input, c_context, mode="new")
    saved, rules, identity = review_bindings(c_input, result)
    service = reviewer(c_input, c_context, result)
    if fault == "identity":
        identity.invocation_id = c_input.request.invocation_id
    elif fault == "hash":
        identity.payload_hash = "0" * 64
    elif fault == "version":
        identity.expected_proposal_version = 2
    elif fault == "context":
        c_context.versions.inventory_version += 1
    elif fault == "input":
        c_input.scope.input_version += 1
    elif fault == "snapshot":
        result.evidence.generation_id = "tampered"
    elif fault == "eligible":
        rules.eligible_option_ids = ["nonexistent"]
    elif fault == "steps":
        result.candidates[0].steps[0].text = "篡改工序"
    verdict = service(c_input, result, saved, rules, identity)
    assert (
        not verdict.passed
        and verdict.approved_option_ids == []
        and not verdict.can_revise
    )


def test_recommended_rejection_does_not_replace_recommendation(c_input, c_context):
    second = candidate(candidate_id="second")
    result, _ = planner([candidate(), second]).plan(c_input, c_context, mode="new")
    saved, rules, identity = review_bindings(c_input, result)

    def model(schema, prompt, data):
        if data["candidate"]["candidate_id"] == "draft":
            return RevisionAssessment(
                semantic_ok=False, issues=["需要澄清改造步骤"], repairable=True
            )
        return RevisionAssessment(semantic_ok=True)

    verdict = reviewer(c_input, c_context, result, model)(
        c_input, result, saved, rules, identity
    )
    assert (
        not verdict.passed
        and verdict.approved_option_ids == ["second"]
        and verdict.can_revise
    )
    assert result.recommended_candidate_id == "draft"


def test_revise_once_requires_new_version_and_hash(c_input, c_context):
    first, _ = planner([candidate()]).plan(c_input, c_context, mode="new")
    current = [first]
    calls = []

    def save(draft, previous):
        current[0] = draft
        return review_bindings(
            c_input, draft, previous.expected_proposal_version + 1 if previous else 1
        )[0]

    def identity(_, saved):
        return review_bindings(c_input, current[0], saved.expected_proposal_version)[2]

    service = GeneratedMealReviewer(
        lambda *args: RevisionAssessment(
            semantic_ok=False, issues=["改写步骤说明"], repairable=True
        ),
        read_context=lambda _: c_context,
        read_evidence=lambda *args: current[0].evidence,
        read_checks=lambda *args: {
            digest(c.model_dump(mode="json")): check(c, c_input, c_context)
            for c in current[0].candidates
        },
        clock=lambda: NOW,
    )

    def revise(value, old, issues):
        calls.append(1)
        updated = deepcopy(old)
        updated.candidates[0].rationale = "修订后仍须重新复核"
        updated.evidence.candidates = deepcopy(updated.candidates)
        return updated

    output = review_generated(
        c_input,
        first,
        clock=lambda: NOW,
        save=save,
        validate=lambda v, r, s: RuleVerdict(
            **s.model_dump(), passed=True, eligible_option_ids=["draft"]
        ),
        identity=identity,
        review=service,
        record=lambda *args: None,
        revise=revise,
    )
    assert calls == [1] and output["revisions"] == 1 and not output["verdict"]["passed"]
    assert output["saved"]["expected_proposal_version"] == 2


def test_workflow_preserves_existing_new_and_search_not_called(
    c_input, c_context, c_found
):
    class ForbiddenWeb:
        def expand(self, *args, **kwargs):
            pytest.fail("unexpected search")

    run = MealPlanningWorkflow(planner([]), web=ForbiddenWeb()).run(
        c_input, c_context, c_found
    )
    assert run["conventional"]["proposal"] and run["extension"] is None


def test_missing_user_facts_never_trigger_web(c_input, c_context, c_found):
    c_input.conditions["c_planning"]["people"] = None

    class ForbiddenWeb:
        def expand(self, *args, **kwargs):
            pytest.fail("missing people searched web")

    run = MealPlanningWorkflow(planner([]), web=ForbiddenWeb()).run(
        c_input, c_context, c_found, innovation=True
    )
    assert "people" in run["conventional"]["missing_fields"]


def test_workflow_explores_and_reuses_web_and_generation_receipts(
    c_input, c_context, c_found
):
    from fridge_agents.planning.web_recipes import WebExplorer, WebLedger
    from test_web_recipes import Port

    c_found.items = []
    port = Port()
    service = MealPlanningWorkflow(
        planner([candidate()]),
        web=WebExplorer(port, persist=lambda _: None, clock=lambda: NOW),
    )
    ledger = WebLedger(
        task_id=c_input.request.task_id, context_id=c_context.context_id
    ).model_dump(mode="json")
    first = service.run(c_input, c_context, c_found, innovation=True, ledger=ledger)
    assert first["web"]["status"] == "ok" and first["extension"]["candidates"]
    assert len(port.calls) == 2 and not first["extension"]["public_payload_ready"]
    repeated = service.run(
        c_input,
        c_context,
        c_found,
        innovation=True,
        ledger=first["ledger"],
        receipt=first["generation_receipt"],
    )
    assert repeated["extension"] == first["extension"] and len(port.calls) == 2


def test_workflow_local_outage_does_not_start_expansion(c_input, c_context, c_found):
    from fridge_agents.planning.web_recipes import WebExplorer, WebLedger
    from test_web_recipes import Port

    c_found.items = []
    port = Port()
    service = MealPlanningWorkflow(
        planner([]), web=WebExplorer(port, persist=lambda _: None, clock=lambda: NOW)
    )
    output = service.run(
        c_input,
        c_context,
        c_found,
        local_status="unavailable",
        ledger=WebLedger(
            task_id=c_input.request.task_id, context_id=c_context.context_id
        ).model_dump(mode="json"),
    )
    assert not port.calls and output["extension"] is None


def test_model_failure_sanitized_and_deadline_checked_after_generation(
    c_input, c_context
):
    def broken(*args):
        raise RuntimeError("private-model-key")

    service = MealExtensionPlanner(broken, clock=lambda: NOW)
    with pytest.raises(ValueError, match="CANDIDATE_GENERATION_FAILED") as error:
        service.plan(c_input, c_context, mode="new")
    assert "private" not in str(error.value)
    current = [NOW]

    def slow(*args):
        current[0] = c_input.request.execution_not_after
        return CandidateBatch(candidates=[candidate()])

    with pytest.raises(ValueError, match="EXECUTION_EXPIRED"):
        MealExtensionPlanner(slow, clock=lambda: current[0]).plan(
            c_input, c_context, mode="new"
        )


def test_review_timeout_after_semantic_call_clears_approvals(c_input, c_context):
    output, _ = planner([candidate()]).plan(c_input, c_context, mode="new")
    saved, rules, identity = review_bindings(c_input, output)
    current = [NOW]

    def slow(*args):
        current[0] = identity.execution_not_after
        return RevisionAssessment(semantic_ok=True)

    service = reviewer(c_input, c_context, output, slow)
    service.clock = lambda: current[0]
    verdict = service(c_input, output, saved, rules, identity)
    assert not verdict.passed and not verdict.approved_option_ids


def test_revision_cannot_reuse_same_content(c_input, c_context):
    output, _ = planner([candidate()]).plan(c_input, c_context, mode="new")
    saved, rules, identity = review_bindings(c_input, output)
    service = reviewer(
        c_input,
        c_context,
        output,
        lambda *args: RevisionAssessment(
            semantic_ok=False, issues=["澄清"], repairable=True
        ),
    )
    with pytest.raises(ValueError, match="REVISION_UNCHANGED"):
        review_generated(
            c_input,
            output,
            clock=lambda: NOW,
            save=lambda *args: saved,
            validate=lambda *args: rules,
            identity=lambda *args: identity,
            review=service,
            record=lambda *args: None,
            revise=lambda *args: output,
        )


def test_required_lot_unavailable_cannot_be_replaced(c_input, c_context):
    c_input.conditions["c_planning"]["required_lot_ids"] = ["missing-lot"]
    assert "REQUIRED_LOT_UNAVAILABLE" in problems(candidate(), c_input, c_context)


def test_hard_facts_do_not_become_repairable(c_input, c_context):
    output, _ = planner([candidate()]).plan(c_input, c_context, mode="new")
    saved, rules, identity = review_bindings(c_input, output)
    service = reviewer(c_input, c_context, output)
    c_context.inventory[0].expires_at = NOW
    verdict = service(c_input, output, saved, rules, identity)
    assert not verdict.passed and not verdict.can_revise


def test_ranking_keeps_explicit_preferences_ahead_of_mature_history(c_input, c_context):
    from fridge_agents.planning.meal_extensions import rank_candidates

    first, second = candidate(preferences=["清淡"]), candidate(candidate_id="second")
    c_input.conditions["c_planning"]["preferences"] = ["清淡"]
    c_input.conditions["c_planning"]["history"] = {
        "effective_dates": [
            (NOW.date() - timedelta(days=n)).isoformat() for n in range(10)
        ],
        "preferred_recipe_ids": ["second"],
    }
    assert (
        rank_candidates([second, first], c_input, c_context, now=NOW)[0].candidate_id
        == "draft"
    )


def test_model_parse_repair_reuses_saved_search(c_input, c_context, c_found):
    from fridge_agents.planning.web_recipes import WebExplorer, WebLedger
    from test_web_recipes import Port

    c_found.items = []
    port, saved = Port(), []
    web = WebExplorer(
        port, persist=lambda state: saved.append(deepcopy(state)), clock=lambda: NOW
    )
    broken = MealExtensionPlanner(
        lambda *args: {"invalid": "model data"}, clock=lambda: NOW
    )
    initial = WebLedger(
        task_id=c_input.request.task_id, context_id=c_context.context_id
    ).model_dump(mode="json")
    with pytest.raises(ValueError, match="GENERATION_FAILED"):
        MealPlanningWorkflow(broken, web=web).run(
            c_input, c_context, c_found, innovation=True, ledger=initial
        )
    result = MealPlanningWorkflow(planner([candidate()]), web=web).run(
        c_input, c_context, c_found, innovation=True, ledger=saved[-1]
    )
    assert result["extension"]["candidates"] and len(port.calls) == 2


def test_reheat_loads_dedicated_instruction(c_input, c_context):
    draft = leftovers(c_input, c_context, "reheat")

    def model(schema, prompt, data):
        assert "只输出 mode=reheat" in prompt
        return CandidateBatch(candidates=[draft])

    service = MealExtensionPlanner(
        model,
        preparation_port=lambda raw, v, c: check(
            CandidateDraft.model_validate(raw), v, c
        ),
        clock=lambda: NOW,
    )
    output, _ = service.plan(c_input, c_context, mode="reheat")
    assert output.candidates


def test_explicit_innovation_does_not_require_complete_local_recipe_facts(
    c_input, c_context, c_found
):
    from fridge_agents.planning.web_recipes import WebExplorer, WebLedger
    from test_web_recipes import Port

    c_input.conditions["c_planning"]["recipe_facts"] = {}
    port = Port()
    result = MealPlanningWorkflow(
        planner([candidate()]),
        web=WebExplorer(port, persist=lambda _: None, clock=lambda: NOW),
    ).run(
        c_input,
        c_context,
        c_found,
        innovation=True,
        ledger=WebLedger(
            task_id=c_input.request.task_id, context_id=c_context.context_id
        ).model_dump(mode="json"),
    )
    assert len(port.calls) == 2 and result["extension"]["candidates"]


def test_coverage_expansion_retains_existing_feasible_new(c_input, c_context, c_found):
    from fridge_agents.planning.web_recipes import WebExplorer, WebLedger
    from test_web_recipes import Port

    port = Port(fail_extract=True)
    output = MealPlanningWorkflow(
        planner([]), web=WebExplorer(port, persist=lambda _: None, clock=lambda: NOW)
    ).run(
        c_input,
        c_context,
        c_found,
        local_status="coverage_insufficient",
        ledger=WebLedger(
            task_id=c_input.request.task_id, context_id=c_context.context_id
        ).model_dump(mode="json"),
    )
    assert (
        output["conventional"]["proposal"] and output["web"]["status"] == "unavailable"
    )
