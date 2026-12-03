"""④合成资料演示：全部模型、②、制作核验、保存与规则回执均为替身。"""

import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path

from fridge_bridge.business import ContextResult
from fridge_bridge.contracts import digest
from fridge_bridge.runtime import PlannerRequest, ReviewerRequest

from fridge_agents.orchestration.meal import MealInput, RecipeSearchData
from fridge_agents.orchestration.review import RuleVerdict, SavedDraft
from fridge_agents.planning.generated_review import (
    GeneratedMealReviewer,
    RevisionAssessment,
)
from fridge_agents.planning.meal_evidence import (
    CandidateBatch,
    CandidateDraft,
    ExtensionResult,
    LeftoverEvidence,
    PreparationCheck,
    RecipeSnapshot,
)
from fridge_agents.planning.meal_extensions import (
    MealExtensionPlanner,
    MealPlanningWorkflow,
)
from fridge_agents.planning.web_recipes import (
    SearchHit,
    SearchReply,
    WebExplorer,
    WebLedger,
)


def run_fixture(path, scenario):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if raw["mode"] != "offline_fixture":
        raise ValueError("FIXTURE_ONLY")
    now = datetime.fromisoformat(raw["clock"])
    context = ContextResult.model_validate(raw["context"])
    value = MealInput(
        request=PlannerRequest.model_validate(raw["request"]),
        scope=raw["scope"],
        retrieval={"mode": "dependent"},
        conditions=raw["conditions"],
    )
    found = RecipeSearchData.model_validate(raw["recipes"])
    mode = (
        "reheat"
        if scenario == "reheat"
        else "remix"
        if scenario in {"remix", "leftover-rejected", "missing-history"}
        else "new"
    )
    use_leftover = mode in {"reheat", "remix"}
    if use_leftover:
        lot = context.inventory[0]
        lot.name, lot.quantity, lot.unit, lot.category = "熟饭", "200", "g", "leftover"
        evidence = LeftoverEvidence(
            lot_id=lot.lot_id,
            context_id=context.context_id,
            input_version=value.scope.input_version,
            inventory_version=context.versions.inventory_version,
            lot_hash=digest(lot.model_dump(mode="json")),
            decision="do_not_store"
            if scenario == "leftover-rejected"
            else "conditional_storage",
            applicable_modes=[mode],
            components=["米饭"],
            cooked_at=None
            if scenario == "missing-history"
            else now - timedelta(hours=2),
            storage_started_at=now - timedelta(hours=1),
            assessed_at=now,
            valid_until=now + timedelta(hours=1),
            reference_id="fixture-B",
        )
        value.conditions["c_planning"]["leftover_evidence"] = {
            lot.lot_id: evidence.model_dump(mode="json")
        }
    model_calls, port_calls, persisted = [], [], []

    def model(schema, instruction, data):
        model_calls.append("fixed-response")
        first = context.inventory[0]
        ingredients = [
            {
                "lot_id": first.lot_id,
                "name": first.name,
                "quantity": "100" if use_leftover else first.quantity,
                "unit": first.unit,
            }
        ]
        return CandidateBatch(
            candidates=[
                CandidateDraft(
                    candidate_id="fixture-generated",
                    mode=mode,
                    experimental=True,
                    title="固定样例配方",
                    ingredients=ingredients,
                    steps=[
                        {
                            "text": "固定工序样例，尚未经过真实制作核验。",
                            "origin": "model",
                        }
                    ],
                    required_equipment=value.conditions["c_planning"][
                        "available_equipment"
                    ],
                    minutes=10,
                    servings=value.conditions["c_planning"]["people"],
                    rationale="仅用于离线流程演示",
                )
            ]
        )

    def preparation(raw, value, context):
        return PreparationCheck(
            candidate_hash=digest(raw),
            context_hash=digest(context.model_dump(mode="json")),
            input_version=value.scope.input_version,
            reference_id="fixture-preparation",
            assessed_at=now,
            valid_until=now + timedelta(hours=1),
            status="applicable",
        )

    class Port:
        def search(self, query, execution):
            port_calls.append(
                {"kind": "search", "operation_id": execution.operation_id}
            )
            urls = ["https://recipes.example/a"] + (
                ["https://recipes.example/b"] if scenario == "web-partial" else []
            )
            return SearchReply(
                status="ok", hits=[SearchHit(url=url, title="合成资料") for url in urls]
            )

        def extract(self, url, execution):
            port_calls.append(
                {"kind": "extract", "operation_id": execution.operation_id}
            )
            if url.endswith("b"):
                raise TimeoutError("fixed simulated failure")
            content = "固定来源正文：此文本仅验证来源快照，不是实际菜谱。"
            return RecipeSnapshot(
                source_id="fixture-source",
                url=url,
                content=content,
                content_hash=digest(content),
                retrieved_at=now,
            )

    web = WebExplorer(
        None if scenario == "no-reference-experiment" else Port(),
        persist=lambda state: persisted.append(state),
        clock=lambda: now,
    )
    extension = MealExtensionPlanner(
        model, preparation_port=preparation, clock=lambda: now
    )
    if scenario != "new":
        found.items = []
    workflow = MealPlanningWorkflow(extension, web=web)
    ledger = WebLedger(
        task_id=value.request.task_id, context_id=context.context_id
    ).model_dump(mode="json")
    output = workflow.run(
        value,
        context,
        found,
        mode=mode,
        innovation=scenario not in {"new", "leftover-rejected", "missing-history"},
        ledger=ledger,
    )
    verdict = None
    if output["extension"] and output["extension"]["candidates"]:
        generated = ExtensionResult.model_validate(output["extension"])
        saved = SavedDraft(
            result_ref="fixture-draft",
            expected_proposal_version=1,
            payload_hash=digest(generated.model_dump(mode="json")),
        )
        rules = RuleVerdict(
            **saved.model_dump(),
            passed=True,
            eligible_option_ids=[
                candidate.candidate_id for candidate in generated.candidates
            ],
        )
        request = value.request.model_dump(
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
            **request,
            invocation_id="fixture-review",
            planner_invocation_id=value.request.invocation_id,
            **saved.model_dump(),
        )
        checks = {
            digest(candidate.model_dump(mode="json")): preparation(
                candidate.model_dump(mode="json"), value, context
            )
            for candidate in generated.candidates
        }
        reviewer = GeneratedMealReviewer(
            lambda *args: (
                RevisionAssessment(semantic_ok=False, issues=["固定拒绝样例"])
                if scenario == "review-rejected"
                else RevisionAssessment(semantic_ok=True)
            ),
            read_context=lambda _: context,
            read_evidence=lambda *args: generated.evidence,
            read_checks=lambda *args: checks,
            clock=lambda: now,
        )
        verdict = reviewer(value, generated, saved, rules, identity).model_dump(
            mode="json"
        )
    return {
        "scenario": scenario,
        "fixture_origin": "synthetic",
        "external_requests": 0,
        "real_model_called": False,
        "real_B_assessment": False,
        "real_preparation_check": False,
        "database_written": False,
        "user_confirmed": False,
        "model_version": "fixture-only",
        "instruction_version": "meal-extensions-v1",
        "fixed_model_calls": len(model_calls),
        "simulated_port_calls": port_calls,
        "persisted_ledger_snapshots": len(persisted),
        "result": output,
        "review": verdict,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=[
            "new",
            "reheat",
            "remix",
            "leftover-rejected",
            "missing-history",
            "web-partial",
            "review-rejected",
            "no-reference-experiment",
        ],
        default="remix",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path(__file__).with_name("meal_examples.fixture.json"),
    )
    args = parser.parse_args()
    print(
        json.dumps(
            run_fixture(args.fixture, args.scenario), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
