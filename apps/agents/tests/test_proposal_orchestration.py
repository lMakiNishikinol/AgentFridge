"""按提案版本、哈希和独立身份验证审查扩展图。"""

from dataclasses import replace

import pytest
from fridge_bridge.business import ProposalCreate, proposal_hash
from fridge_bridge.runtime import ReviewerRequest
from test_orchestration import identity as identity
from test_orchestration import planner_request as planner_request

from fridge_agents.orchestration.meal import RunScope
from fridge_agents.orchestration.review import (
    ReviewInput,
    ReviewServices,
    ReviewVerdict,
    RuleVerdict,
    SavedDraft,
    build_review_graph,
)


@pytest.fixture
def proposal():
    return ProposalCreate.model_validate(
        {
            "kind": "meal",
            "payload": {
                "options": [
                    {
                        "option_id": "good",
                        "mode": "new",
                        "title": "番茄炒蛋",
                        "ingredients": [{"name": "鸡蛋"}],
                        "steps": ["做熟"],
                    },
                    {
                        "option_id": "missing",
                        "mode": "new",
                        "title": "清蒸鱼",
                        "ingredients": [{"name": "鲈鱼"}],
                        "steps": ["蒸熟"],
                    },
                ]
            },
            "sources": [],
            "expected_versions": {"inventory_version": 3, "profile_version": 2},
        }
    )


@pytest.fixture
def review_input(planner_request, proposal):
    return ReviewInput(
        request=planner_request,
        proposal=proposal,
        scope=RunScope(household_id="house-1", task_id=planner_request.task_id, input_version=1),
    )


@pytest.fixture
def review_services():
    def save(value, previous):
        return SavedDraft(
            result_ref="draft-1",
            expected_proposal_version=1 if previous is None else 2,
            payload_hash=proposal_hash(value.proposal),
        )

    def identity(value, saved):
        raw = value.request.model_dump()
        return ReviewerRequest(
            **{
                key: raw[key]
                for key in (
                    "request_id",
                    "task_id",
                    "context_id",
                    "execution_not_after",
                    "reply_deadline_at",
                    "checkpoint_id",
                )
            },
            invocation_id="reviewer-1",
            planner_invocation_id=value.request.invocation_id,
            **saved.model_dump(),
        )

    def review(value, saved, reviewer):
        return ReviewVerdict(
            **saved.model_dump(),
            passed=True,
            planner_invocation_id=value.request.invocation_id,
            reviewer_invocation_id=reviewer.invocation_id,
            approved_option_ids=["good"],
        )

    return ReviewServices(
        save=save,
        validate=lambda value, saved: RuleVerdict(
            **saved.model_dump(),
            passed=True,
            eligible_option_ids=["good"],
        ),
        review_identity=identity,
        review=review,
        record=lambda *args: None,
    )


def test_mixed_options_only_release_intersection(review_input, review_services):
    result = build_review_graph(review_services).compile().invoke({"input": review_input})["outcome"]
    assert result.ready is True
    assert result.confirmable_option_ids == ["good"]


@pytest.mark.parametrize("problem", ["hash", "identity", "ineligible"])
def test_invalid_review_evidence_is_blocked(review_input, review_services, problem):
    def wrong(value, saved, reviewer):
        result = review_services.review(value, saved, reviewer)
        if problem == "hash":
            return result.model_copy(update={"payload_hash": "0" * 64})
        if problem == "identity":
            return result.model_copy(update={"reviewer_invocation_id": value.request.invocation_id})
        return result.model_copy(update={"approved_option_ids": ["missing"]})

    result = (
        build_review_graph(replace(review_services, review=wrong)).compile().invoke({"input": review_input})
    )
    if problem == "ineligible":
        # 选项存在但未通过 T04：按 blocked 处理并记录问题，不再整轮抛异常。
        assert result["outcome"].error is None
        assert result["outcome"].ready is False
        assert any(
            item.code == "REVIEW_OPTION_NOT_ELIGIBLE"
            for item in result["outcome"].issues
        )
        return
    assert result["outcome"].error.code == "PROPOSAL_PROCESSING_FAILED"
    assert result["outcome"].ready is False


def test_revision_is_limited_to_one_and_reruns_guards(review_input, review_services):
    calls = []

    def reject(value, saved):
        calls.append(saved.expected_proposal_version)
        return RuleVerdict(**saved.model_dump(), passed=False, can_revise=True)

    def revise(value, issues):
        proposal = value.proposal.model_dump(mode="json")
        proposal["payload"]["options"][0]["title"] = "修订番茄炒蛋"
        return ProposalCreate.model_validate(proposal)

    graph = build_review_graph(replace(review_services, validate=reject, revise=revise)).compile()
    result = graph.invoke({"input": review_input})
    assert calls == [1, 2]
    assert result["revisions"] == 1
    assert result["outcome"].ready is False


def test_same_identity_is_blocked_before_calling_reviewer(review_input, review_services):
    def identity(value, saved):
        return review_services.review_identity(value, saved).model_copy(
            update={"invocation_id": value.request.invocation_id}
        )

    def unexpected(*args):
        pytest.fail("规划身份不应进入独立复核调用")

    graph = build_review_graph(
        replace(review_services, review_identity=identity, review=unexpected)
    ).compile()
    outcome = graph.invoke({"input": review_input})["outcome"]
    assert outcome.error.code == "PROPOSAL_PROCESSING_FAILED"
