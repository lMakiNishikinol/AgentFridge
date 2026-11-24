"""固定资料演示。所有保存、T04、T05 和模型都是明确的内存替身。"""

import argparse
import json
from datetime import datetime
from pathlib import Path

from fridge_bridge.business import ContextResult, proposal_hash
from fridge_bridge.runtime import PlannerRequest, ReviewerRequest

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
from fridge_agents.planning.meal import MealPlanner
from fridge_agents.planning.models import HealthExtraction, ReviewAssessment
from fridge_agents.planning.reviewer import IndependentReviewer
from fridge_agents.planning.turn import apply_current_conditions


def run_fixture(path: Path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw["mode"] != "offline_fixture":
        raise ValueError("演示只接受明确标注的固定样例")
    now = datetime.fromisoformat(raw["clock"])
    request = PlannerRequest.model_validate(raw["request"])
    context = ContextResult.model_validate(raw["context"])
    recipes = RecipeSearchData.model_validate(raw["recipes"])
    health = HealthHandler(
        lambda *a: HealthExtraction.model_validate(raw["health_extraction"]),
        clock=lambda: now,
    )
    health_state = health.plan(request, context)
    value = MealInput(
        request=request,
        scope=RunScope.model_validate(raw["scope"]),
        retrieval=RetrievalPlan(mode="dependent"),
        conditions=raw["conditions"],
    )
    value = apply_current_conditions(value, health_state)
    planner = MealPlanner(clock=lambda: now)
    graph = build_meal_graph(
        MealServices(
            read_context=lambda v: ScopedRead(scope=v.scope, data=context),
            search=lambda v, query: ScopedRead(scope=v.scope, data=recipes),
            build_query=planner.build_query,
            check_requirements=planner.check_requirements,
            meal_handler=planner,
        )
    ).compile()
    meal = graph.invoke({"input": value})["result"]
    reviewer = IndependentReviewer(
        lambda *a: ReviewAssessment(semantic_ok=True),
        read_context=lambda v: context,
        meal_evidence=lambda v: (value, recipes),
        clock=lambda: now,
    )
    outcomes = {}
    for result in (health_state["result"], meal):
        if result.proposal is None:
            continue
        review_input = ReviewInput(
            request=request, scope=value.scope, proposal=result.proposal
        )

        def save(v, old):
            return SavedDraft(
                result_ref="fixture-" + v.proposal.kind,
                expected_proposal_version=1,
                payload_hash=proposal_hash(v.proposal),
            )

        def identity(v, saved):
            common = {
                key: getattr(request, key)
                for key in (
                    "request_id",
                    "task_id",
                    "context_id",
                    "checkpoint_id",
                    "execution_not_after",
                    "reply_deadline_at",
                )
            }
            return ReviewerRequest(
                **common,
                **saved.model_dump(),
                invocation_id="fixture-reviewer-" + v.proposal.kind,
                planner_invocation_id=request.invocation_id,
            )

        def validate(v, saved):
            options = (
                [option.option_id for option in v.proposal.payload.options]
                if v.proposal.kind == "meal"
                else []
            )
            return RuleVerdict(
                **saved.model_dump(), passed=True, eligible_option_ids=options
            )

        review_graph = build_review_graph(
            ReviewServices(
                save=save,
                validate=validate,
                review_identity=identity,
                review=reviewer,
                record=lambda *a: None,
            )
        ).compile()
        outcome = review_graph.invoke({"input": review_input})["outcome"]
        outcomes[result.proposal.kind] = outcome.model_dump(mode="json")
    return {
        "mode": "offline_fixture",
        "external_requests": 0,
        "model": "fixture-only",
        "business_tools": "in-memory substitutes; not T04/T05 acceptance",
        "user_confirmed": False,
        "health": health_state["result"].model_dump(mode="json"),
        "current_conditions": health_state.get("current_conditions", {}),
        "meal": meal.model_dump(mode="json"),
        "review_outcomes": outcomes,
    }


EXAMPLE_FIXTURE = (
    Path(__file__).resolve().parents[3] / "examples" / "c_planning.fixture.json"
)


def main():
    parser = argparse.ArgumentParser(
        description="C 的③④离线演示；不调用真实模型或业务工具"
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=EXAMPLE_FIXTURE if EXAMPLE_FIXTURE.exists() else None,
        help="离线固定样例；仓库内运行时可省略，默认 examples/c_planning.fixture.json",
    )
    parser.add_argument(
        "--role",
        choices=["health", "meal"],
        help="只输出③或④的单角色视图；省略时输出③④与复核的完整结果",
    )
    args = parser.parse_args()
    if args.fixture is None:
        parser.error("未找到仓库内固定样例，请显式传入 --fixture")
    if args.role:
        from fridge_agents.planning.entrypoints import build_role_output

        print(
            json.dumps(
                build_role_output(args.role, args.fixture), ensure_ascii=False, indent=2
            )
        )
        return
    print(json.dumps(run_fixture(args.fixture), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
