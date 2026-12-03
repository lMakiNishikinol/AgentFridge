"""对照 A 的 H04/H07/H08/R02 和⑤的边界反例。"""

from datetime import timedelta
from itertools import repeat

import pytest
from fridge_agents.errors import AgentFailure
from fridge_agents.planning.evidence import explicit_clear
from fridge_agents.planning.generated_review import review_generated
from fridge_agents.planning.interview import (
    InterviewState,
    InterviewTurn,
    SummaryInput,
    SummaryOutput,
    summarize,
)
from fridge_agents.planning.night.preferences import (
    ExtractedPreference,
    aggregate_preferences,
    build_night_handler,
)
from fridge_bridge.business import ContextResult
from test_c_planning import NOW as MEAL_NOW
from test_meal_extensions import candidate, planner, review_bindings
from test_night_preferences import _batch, _evidence, _request
from test_planning_interview import fact, handler, initial, turn

pytest_plugins = ["test_c_planning"]


def test_default_profile_version_zero_can_start_and_restore_interview():
    service, model = handler({"intent": "profile", "facts": [fact()]})
    state = initial()
    state["profile_version"] = 0
    value = turn().model_copy(update={"profile_version": 0})
    first = service.advance(state, value)
    assert first["profile_version"] == first["preview"]["profile_version"] == 0
    assert first["preview"]["changes"] == {"preferences": ["清淡"]}
    restored = InterviewState.model_validate_json(
        InterviewState.model_validate(first).model_dump_json()
    ).model_dump(mode="json")
    assert service.advance(restored, value) == first
    assert len(model.calls) == 1


def test_profile_zero_to_one_refresh_retains_correction_and_replay_guards():
    service, _ = handler(
        {"intent": "profile", "facts": [fact()]},
        {"intent": "correct", "facts": [fact(2, "少糖", supersedes=["f1"])]},
    )
    state = initial()
    state["profile_version"] = 0
    old_turn = turn().model_copy(update={"profile_version": 0})
    first = service.advance(state, old_turn)
    context = ContextResult.model_validate(
        {
            "context_id": "home",
            "versions": {"profile_version": 1, "inventory_version": 0},
            "profile": {"explicit": {"preferences": ["微辣"]}, "inferred": []},
            "inventory": [],
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )
    refreshed = service.refresh(first, context)
    assert refreshed["profile_version"] == 1
    assert refreshed["receipts"] == first["receipts"]
    assert refreshed["profile_conflicts"] == {"preferences": ["f1"]}
    with pytest.raises(ValueError, match="STALE_PROFILE_VERSION"):
        service.advance(refreshed, old_turn)
    corrected = service.advance(
        refreshed, turn(2, "纠正：全家偏好少糖", reply_to_question="profile-conflict")
    )
    assert corrected["preview"]["profile_version"] == 1
    assert corrected["preview"]["changes"] == {"preferences": ["微辣", "少糖"]}


@pytest.mark.parametrize("invalid_version", [True, -1])
@pytest.mark.parametrize(
    "schema", [InterviewState, InterviewTurn, SummaryInput, SummaryOutput]
)
def test_interview_profile_versions_follow_strict_public_version(
    schema, invalid_version
):
    payload = {
        InterviewState: initial(),
        InterviewTurn: turn().model_dump(mode="json"),
        SummaryInput: {"facts": [], "profile_version": 0},
        SummaryOutput: {
            "changes": {},
            "bindings": {},
            "unknown_fields": [],
            "self_reports": [],
            "profile_version": 0,
            "evidence_hash": "fixture",
        },
    }[schema]
    with pytest.raises(ValueError):
        schema.model_validate({**payload, "profile_version": invalid_version})


def test_recovered_replacement_requires_the_same_explicit_correction_as_live_input():
    service, _ = handler(
        {"intent": "profile", "facts": [fact()]},
        {"intent": "profile", "facts": [fact(2, "微辣")]},
    )
    first = service.advance(initial(), turn())
    state = service.advance(first, turn(2, "全家偏好微辣"))
    assert state["preview"]["changes"] == {"preferences": ["清淡", "微辣"]}
    state["preview"] = None
    state["facts"][1]["supersedes"] = ["f1"]
    with pytest.raises(ValueError, match="LEDGER_CORRECTION_NOT_EXPLICIT"):
        InterviewState.model_validate(state)

    service, _ = handler(
        {"intent": "correct", "facts": [fact(2, "微辣", supersedes=["f1"])]},
        {"intent": "correct", "facts": [fact(2, "微辣", supersedes=["f1"])]},
    )
    with pytest.raises(ValueError, match="CORRECTION_NOT_EXPLICIT"):
        service.advance(first, turn(2, "全家偏好微辣"))
    corrected = service.advance(first, turn(2, "纠正：全家偏好微辣"))
    assert corrected["preview"]["changes"] == {"preferences": ["微辣"]}
    assert InterviewState.model_validate(corrected).preview.changes == {
        "preferences": ["微辣"]
    }


def test_same_message_replacement_is_rejected_live_and_on_restore():
    text = "全家偏好清淡，纠正：全家偏好微辣"
    facts = [fact(), fact(2, "微辣", message_id="m1", supersedes=["f1"])]
    service, _ = handler({"intent": "correct", "facts": facts})
    with pytest.raises(ValueError, match="CORRECTION_REFERENCE_INVALID"):
        service.advance(initial(), turn(text=text))

    state = {**initial(), "messages": {"m1": text}, "facts": facts}
    with pytest.raises(ValueError, match="LEDGER_CORRECTION_INVALID"):
        InterviewState.model_validate(state)


@pytest.mark.parametrize(
    "text,family",
    [
        ("是", True),
        ("是的。", True),
        ("全家都适用", True),
        ("只对我", False),
        ("不是全家", False),
    ],
)
def test_short_scope_reply_binds_original_message_without_model(text, family):
    service, model = handler(
        {
            "intent": "profile",
            "facts": [{**fact(), "quote": "我偏好清淡", "scope": "personal"}],
        }
    )
    state = service.advance(initial(), turn(text="我偏好清淡"))
    question = state["pending_question"]
    result = service.advance(state, turn(2, text, reply_to_question=question["key"]))
    assert result["next_action"] == "preview" and len(model.calls) == 1
    assert (
        result["facts"][0]["message_id"] == "m1"
        and result["facts"][0]["scope"] == "personal"
    )
    assert result["scope_confirmations"][0]["message_id"] == "m2"
    if family:
        assert result["preview"]["changes"] == {"preferences": ["清淡"]}
        assert result["preview"]["scope_bindings"] == {"preferences": ["m2"]}
    else:
        assert result["preview"]["changes"] == {}
    assert (
        result["preview"]["preview_text"]
        and not result["preview"]["public_payload_ready"]
    )
    assert (
        service.advance(result, turn(2, text, reply_to_question=question["key"]))
        == result
    )


def test_default_reference_and_confirmed_profile_are_passed_to_model():
    service, model = handler(
        {"intent": "consult", "answer": "仅使用已有参考，其他信息未知。"}
    )
    service.advance(initial(), turn(text="默认信息有哪些"))
    assert model.calls[0]["default_reference"] == initial()["default_reference"]
    assert model.calls[0]["explicit_profile"] is None


@pytest.mark.parametrize("fault", ["quote", "changes", "text", "scope_bindings"])
def test_checkpoint_or_summary_tampering_is_not_silently_replayed(fault):
    service, _ = handler({"intent": "profile", "facts": [fact()]})
    state = service.advance(initial(), turn())
    if fault == "quote":
        state["facts"][0]["quote"] = "伪造证据"
    elif fault == "changes":
        state["preview"]["changes"] = {"excluded_foods": []}
    elif fault == "text":
        state["preview"]["preview_text"] = "添加没有依据的身体结论"
    else:
        state["preview"]["scope_bindings"] = {"preferences": ["invented-message"]}
    with pytest.raises(ValueError):
        service.advance(state, turn())


def test_summary_requires_actual_message_ledger():
    with pytest.raises(ValueError, match="LEDGER_EVIDENCE"):
        summarize(SummaryInput(facts=[fact()], profile_version=1))


def test_valid_legacy_preview_is_rebuilt_from_preserved_ledger():
    service, _ = handler({"intent": "profile", "facts": [fact()]})
    snapshot = service.advance(initial(), turn())
    snapshot["preview"]["strategy_version"] = "profile-summary-v1"
    snapshot["preview"]["evidence_hash"] = "old-policy-hash"
    snapshot["preview"].pop("preview_text")
    snapshot["preview"].pop("scope_bindings")
    restored = InterviewState.model_validate(snapshot)
    assert restored.preview.strategy_version == "profile-summary-v2"
    assert restored.preview.changes == {"preferences": ["清淡"]}
    assert restored.preview.preview_text and restored.messages == snapshot["messages"]


def test_profile_refresh_blocks_old_interview_override_until_explicit_correction():
    service, _ = handler({"intent": "profile", "facts": [fact()]})
    first = service.advance(initial(), turn())
    context = ContextResult.model_validate(
        {
            "context_id": "home",
            "versions": {"profile_version": 2, "inventory_version": 1},
            "profile": {"explicit": {"preferences": ["微辣"]}, "inferred": []},
            "inventory": [],
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )
    refreshed = service.refresh(first, context)
    assert (
        refreshed["profile_conflicts"] == {"preferences": ["f1"]}
        and refreshed["next_action"] == "ask"
    )
    value = turn(2, "预览已知部分", action="preview").model_copy(
        update={"profile_version": 2}
    )
    preview = service.advance(refreshed, value)
    assert preview["preview"] is None and preview["next_action"] == "ask"
    service, _ = handler(
        {"intent": "correct", "facts": [fact(3, "少糖", supersedes=["f1"])]}
    )
    value = turn(
        3, "纠正：全家偏好少糖", reply_to_question="profile-conflict"
    ).model_copy(update={"profile_version": 2})
    resolved = service.advance(preview, value)
    assert not resolved["profile_conflicts"]
    assert resolved["preview"]["changes"] == {"preferences": ["微辣", "少糖"]}


def test_refresh_does_not_erase_invocation_reuse_guard():
    service, _ = handler({"intent": "profile", "facts": [fact()]})
    first = service.advance(initial(), turn())
    context = ContextResult.model_validate(
        {
            "context_id": "home",
            "versions": {"profile_version": 2, "inventory_version": 1},
            "profile": {"explicit": {"preferences": ["微辣"]}, "inferred": []},
            "inventory": [],
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )
    state = service.refresh(first, context)
    assert state["receipts"] == first["receipts"]
    with pytest.raises(ValueError, match="INVOCATION_REUSED"):
        service.advance(
            state,
            turn(2, "预览", action="preview").model_copy(
                update={"profile_version": 2, "invocation_id": "call1"}
            ),
        )
    with pytest.raises(ValueError, match="STALE_PROFILE_VERSION"):
        service.advance(state, turn())


@pytest.mark.parametrize(
    "quote",
    [
        "不要清空全家忌口",
        "我没说清空全家偏好",
        "并非没有忌口",
        "别取消所有限制",
        "我没有要求清空全家忌口",
        "我没让你清空全家忌口",
        "我并未要求清空全家忌口",
        "我从未要求清空全家偏好",
    ],
)
def test_negated_clear_cannot_become_empty_list(quote, c_context, c_request):
    assert not explicit_clear(quote)
    service, _ = handler(
        {"intent": "profile", "facts": [{**fact(), "clear": True, "quote": quote}]}
    )
    with pytest.raises(ValueError, match="CLEAR"):
        service.advance(initial(), turn(text=quote))
    from fridge_agents.planning.health import HealthHandler
    from test_c_planning import health_model

    legacy = HealthHandler(
        health_model(
            {"changes": {"preferences": []}, "field_quotes": {"preferences": quote}}
        ),
        clock=lambda: MEAL_NOW,
    )(c_request.model_copy(update={"query": quote}), c_context)
    assert legacy.proposal is None and legacy.error.code == "HEALTH_EVIDENCE_INVALID"


def test_night_generic_extractor_cannot_invent_value_outside_text():
    evidence = [
        _evidence(n, "evaluation", signal=False, text="我喜欢清淡") for n in range(7)
    ]
    request = _request([item.evidence_id for item in evidence])
    result = build_night_handler(
        lambda _: _batch(evidence),
        model_extractor=lambda texts: [
            ExtractedPreference(
                evidence_id=item.evidence_id, key="food_preference", value="海鲜"
            )
            for item in texts
        ],
        clock=lambda: MEAL_NOW,
    )(request)
    assert (
        result.inference is None and result.error.code == "NIGHT_MODEL_EVIDENCE_INVALID"
    )


def test_night_aggregate_public_boundary_is_bounded():
    batch = _batch(
        [_evidence(n, "evaluation", signal=False, text="清淡") for n in range(7)]
    )
    signal = ExtractedPreference(
        evidence_id=batch.evidence[0].evidence_id,
        key="cooking_preference",
        value="清淡",
    )
    with pytest.raises(AgentFailure, match="超过聚合上限"):
        aggregate_preferences(batch, model_preferences=repeat(signal))


@pytest.mark.parametrize(
    "fault", ["task", "context", "request", "planner", "hash", "expired"]
)
def test_review_flow_validates_identity_before_calling_review(
    c_input, c_context, fault
):
    result, _ = planner([candidate()]).plan(c_input, c_context, mode="new")
    saved, rules, identity = review_bindings(c_input, result)
    if fault == "task":
        identity.task_id = "other"
    elif fault == "context":
        identity.context_id = "other"
    elif fault == "request":
        identity.request_id = "other"
    elif fault == "planner":
        identity.planner_invocation_id = "other"
    elif fault == "hash":
        identity.payload_hash = "0" * 64
    else:
        identity.execution_not_after = MEAL_NOW - timedelta(seconds=1)
    with pytest.raises(ValueError):
        review_generated(
            c_input,
            result,
            save=lambda *args: saved,
            validate=lambda *args: rules,
            identity=lambda *args: identity,
            review=lambda *args: pytest.fail("unbound identity reached reviewer"),
            record=lambda *args: pytest.fail("unbound result recorded"),
            clock=lambda: MEAL_NOW,
        )
