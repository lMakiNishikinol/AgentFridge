"""A 的交接 H01-H08：纯图内行为，不冒充主图/数据库验收。"""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from fridge_agents.planning.interview import (
    HealthInterview,
    InterviewState,
    InterviewTurn,
    SupervisorReading,
)
from fridge_agents.planning.skills import load_skill

NOW = datetime(2026, 12, 2, tzinfo=UTC)


def initial():
    return InterviewState(
        task_id="task",
        context_id="home",
        profile_version=1,
        base_profile=None,
        default_reference=["通用成年人膳食参考；未提供数值目标"],
    ).model_dump(mode="json")


def turn(n=1, text="全家偏好清淡", **kwargs):
    return InterviewTurn(
        task_id="task",
        context_id="home",
        message_id=f"m{n}",
        invocation_id=f"call{n}",
        input_version=n,
        profile_version=1,
        execution_not_after=NOW + timedelta(hours=1),
        text=text,
        **kwargs,
    )


def fact(n=1, value="清淡", **kwargs):
    return {
        "fact_id": f"f{n}",
        "message_id": f"m{n}",
        "field": "preferences",
        "value": value,
        "quote": f"全家偏好{value}",
        "certainty": "certain",
        "action": "clear" if kwargs.get("clear") else "correct" if kwargs.get("supersedes") else "set",
        "scope": "family",
        "supersedes": [],
        **kwargs,
    }


class Model:
    """固定模型：主管判读与提取分别按顺序取结果；`calls` 只记提取调用。"""

    def __init__(self, *results, readings=()):
        self.results = iter(results)
        self.readings = list(readings)
        self.calls = []
        self.reads = []

    def __call__(self, schema, prompt, data):
        assert "invocation_id" not in data and "execution_not_after" not in data
        if schema is SupervisorReading:
            self.reads.append(data)
            index = len(self.reads) - 1
            raw = self.readings[index] if index < len(self.readings) else {}
            return schema.model_validate(raw)
        self.calls.append(data)
        return schema.model_validate(next(self.results))


def handler(*results, readings=()):
    model = Model(*results, readings=readings)
    return HealthInterview(model, clock=lambda: NOW), model


def test_summary_keeps_unknown_and_replay_skips_model():
    service, model = handler({"intent": "profile", "facts": [fact()]})
    state = service.advance(initial(), turn())
    assert state["next_action"] == "preview"
    assert state["preview"]["changes"] == {"preferences": ["清淡"]}
    assert state["preview"]["bindings"] == {"preferences": ["f1"]}
    assert "energy_kcal_target" in state["preview"]["unknown_fields"]
    assert not state["preview"]["public_payload_ready"]
    assert service.advance(state, turn()) == state
    assert len(model.calls) == 1


def test_one_question_corrections_and_message_ledger():
    service, model = handler(
        {
            "intent": "profile",
            "facts": [fact()],
            "question": {
                "key": "allergies",
                "text": "还有哪些忌口？",
                "optional": True,
            },
        },
        {"intent": "correct", "facts": [fact(2, "微辣", supersedes=["f1"])]},
    )
    first = service.advance(initial(), turn())
    second = service.advance(
        first, turn(2, "纠正：全家偏好微辣", reply_to_question="allergies")
    )
    assert second["preview"]["changes"] == {"preferences": ["微辣"]}
    assert len(second["facts"]) == 2 and len(second["messages"]) == 2
    assert len(model.calls) == 2


def test_pause_resume_and_optional_skip_do_not_call_model():
    service, model = handler(
        {
            "intent": "profile",
            "question": {
                "key": "optional",
                "text": "有偏好的口味吗？",
                "optional": True,
            },
        }
    )
    first = service.advance(initial(), turn())
    paused = service.advance(first, turn(2, "暂停", action="pause"))
    assert paused["next_action"] == "paused"
    resumed = service.advance(paused, turn(3, "继续", action="resume"))
    assert resumed["pending_question"] == first["pending_question"]
    result = service.advance(
        resumed, turn(4, "跳过", action="skip", reply_to_question="optional")
    )
    assert result["preview"]["changes"] == {} and len(model.calls) == 1


def test_personal_description_is_not_a_family_diagnosis():
    item = {
        "fact_id": "f1",
        "message_id": "m1",
        "field": "self_report",
        "value": "血糖偏高",
        "quote": "我血糖偏高",
        "certainty": "certain",
        "action": "set",
        "scope": "personal",
    }
    service, _ = handler({"intent": "profile", "facts": [item]})
    result = service.advance(initial(), turn(text="我血糖偏高"))
    assert result["preview"]["changes"] == {}
    assert result["preview"]["self_reports"][0]["message_id"] == "m1"


def test_consult_does_not_force_profile():
    service, _ = handler({"intent": "consult", "answer": "目前资料不足，尚不能判断。"})
    result = service.advance(initial(), turn(text="只咨询，不建档"))
    assert result["next_action"] == "answered" and result["preview"] is None


@pytest.mark.parametrize(
    "mutation,code",
    [
        ({"message_id": "other"}, "FACT_EVIDENCE_INVALID"),
        ({"quote": "编造"}, "FACT_EVIDENCE_INVALID"),
        ({"supersedes": ["absent"], "action": "correct"}, "CORRECTION_REFERENCE_INVALID"),
    ],
)
def test_forged_evidence_fails_without_mutating_state(mutation, code):
    item = fact()
    item.update(mutation)
    service, _ = handler({"intent": "profile", "facts": [item]})
    state = initial()
    with pytest.raises(ValueError, match=code):
        service.advance(state, turn())
    assert state["facts"] == []


def test_unconfirmed_family_scope_and_numeric_substring_rejected():
    service, _ = handler(
        {"intent": "profile", "facts": [{**fact(), "quote": "我喜欢清淡"}]}
    )
    state = service.advance(initial(), turn(text="我喜欢清淡"))
    assert state["facts"][0]["scope"] == "family"
    service, _ = handler(
        {
            "intent": "profile",
            "facts": [
                {
                    **fact(),
                    "field": "energy_kcal_target",
                    "value": "1800",
                    "quote": "全家目标18000",
                    "number": "1800",
                    "unit": "千卡",
                }
            ],
        }
    )
    with pytest.raises(ValueError, match="FACT_NUMBER_INVALID"):
        service.advance(initial(), turn(text="全家目标18000"))


def test_version_conflict_exits_before_model():
    service, model = handler()
    value = turn().model_copy(update={"profile_version": 2})
    state = service.advance(initial(), value)
    assert state["next_action"] == "refresh_context" and not model.calls


def test_wrong_scope_expired_and_reused_invocation_are_rejected():
    service, model = handler({"intent": "profile", "facts": [fact()]})
    with pytest.raises(ValueError, match="INTERVIEW_SCOPE"):
        service.advance(initial(), turn().model_copy(update={"context_id": "other"}))
    with pytest.raises(ValueError, match="EXECUTION_EXPIRED"):
        service.advance(
            initial(), turn().model_copy(update={"execution_not_after": NOW})
        )
    result = service.advance(initial(), turn())
    with pytest.raises(ValueError, match="INVOCATION_REUSED"):
        service.advance(result, turn().model_copy(update={"text": "different"}))
    assert len(model.calls) == 1


def test_json_state_roundtrip_in_new_process(tmp_path):
    service, _ = handler(
        {
            "intent": "profile",
            "facts": [fact()],
            "question": {"key": "q", "text": "还有哪些限制？"},
        }
    )
    state = service.advance(initial(), turn())
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    script = "from pathlib import Path;from fridge_agents.planning.interview import InterviewState;import sys;print(InterviewState.model_validate_json(Path(sys.argv[1]).read_text()).model_dump_json())"
    run = subprocess.run(
        [sys.executable, "-B", "-c", script, str(path)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == state


@pytest.mark.parametrize(
    "name",
    ["diet-health-interview", "profile-summary", "meal-exploration", "leftover-remix"],
)
def test_skill_whitelist(name):
    assert load_skill(name)
    with pytest.raises(ValueError):
        load_skill("../" + name)


def test_checkpoint_recovered_by_fresh_process_without_model_replay(tmp_path):
    from typing import TypedDict

    from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
    from langgraph.graph import END, START, StateGraph

    class Envelope(TypedDict):
        snapshot: dict

    service, _ = handler(
        {
            "intent": "profile",
            "facts": [fact()],
            "question": {"key": "q", "text": "还有哪些限制？"},
        }
    )
    state = service.advance(initial(), turn())
    directory = tmp_path / "checkpoints"
    graph = StateGraph(Envelope)
    graph.add_node("carry", lambda s: s)
    graph.add_edge(START, "carry")
    graph.add_edge("carry", END)
    graph.compile(checkpointer=FileCheckpointSaver(directory)).invoke(
        {"snapshot": state}, {"configurable": {"thread_id": "interview-test"}}
    )
    script = """
import json, sys
from pathlib import Path
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.planning.interview import HealthInterview, InterviewTurn
from datetime import datetime
saver = FileCheckpointSaver(Path(sys.argv[1]))
saved = saver.get_tuple({"configurable": {"thread_id": "interview-test"}})
state = saved.checkpoint["channel_values"]["snapshot"]
def fail(*args):
    raise AssertionError("replayed paid model")
turn = InterviewTurn.model_validate_json(sys.argv[2])
result = HealthInterview(fail, clock=lambda: datetime.fromisoformat(sys.argv[3])).advance(state, turn)
print(json.dumps(result))
"""
    run = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            script,
            str(directory),
            turn().model_dump_json(),
            NOW.isoformat(),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == state


def test_explicit_clear_and_numeric_conflict():
    service, _ = handler(
        {
            "intent": "profile",
            "facts": [{**fact(), "clear": True, "action": "clear", "quote": "清空全家偏好"}],
        }
    )
    result = service.advance(initial(), turn(text="清空全家偏好"))
    assert result["preview"]["changes"] == {"preferences": []}
    service, _ = handler(
        {
            "intent": "profile",
            "facts": [
                {
                    **fact(),
                    "field": "energy_kcal_target",
                    "value": "1800",
                    "quote": "全家目标1800",
                    "number": "1800",
                    "unit": "千卡",
                },
                {
                    **fact(),
                    "fact_id": "other",
                    "field": "energy_kcal_target",
                    "value": "2000",
                    "quote": "全家目标2000",
                    "number": "2000",
                    "unit": "千卡",
                },
            ],
        }
    )
    result = service.advance(initial(), turn(text="全家目标1800，全家目标2000"))
    assert result["next_action"] == "ask" and result["preview"] is None


def test_partial_preview_does_not_promote_personal_preference():
    service, _ = handler(
        {
            "intent": "profile",
            "facts": [{**fact(), "scope": "personal", "quote": "我偏好清淡"}],
        }
    )
    first = service.advance(initial(), turn(text="我偏好清淡"))
    assert first["next_action"] == "ask"
    state = service.advance(first, turn(2, "只预览已确认部分", action="preview"))
    assert state["preview"]["changes"] == {}
    assert "family_scope:f1" in state["preview"]["unknown_fields"]


# ---- 过度防御回归：上下文里已经有的信息不要反复问 -------------------------------


def coriander(n=1):
    """截图里的真实场景：全家都不吃香菜。"""
    return {
        "fact_id": f"f{n}",
        "message_id": f"m{n}",
        "field": "excluded_foods",
        "value": "香菜",
        "quote": "我们全家都不吃香菜",
        "certainty": "certain",
        "action": "set",
        "scope": "family",
    }


def answer_to(state, n, text):
    return turn(n, text, reply_to_question=state["pending_question"]["key"])


@pytest.mark.parametrize(
    "reading,expected",
    [
        (SupervisorReading(scope="family"), "family"),
        (SupervisorReading(scope="personal"), "personal"),
    ],
)
def test_supervisor_reading_resolves_scope_question_without_keywords(reading, expected):
    """范围回答由主管判读决定，不再比对“全家/一家子”等关键词。"""
    service, model = handler(
        {
            "intent": "profile",
            "facts": [{**fact(), "scope": "personal", "quote": "我喜欢清淡"}],
        }
    )
    first = service.advance(initial(), turn(text="我喜欢清淡"))
    assert first["next_action"] == "ask" and "全家" in first["pending_question"]["text"]
    second = service.advance(first, answer_to(first, 2, "随便吧"), reading)
    assert second["next_action"] == "preview" and second["pending_question"] is None
    assert second["scope_confirmations"][0]["scope"] == expected
    assert len(model.calls) == 1  # 判读已经给了结论，不再多花一次提取调用


def test_family_scope_follows_supervisor_reading_not_quote_keywords():
    """原文没有“全家”字样时，主管说 family 就按家庭处理；主管说 personal 则不许写进家庭画像。"""
    item = {**fact(), "value": "辣", "quote": "我家宝贝不吃辣"}
    service, _ = handler({"intent": "profile", "facts": [item]})
    accepted_without_supervisor = service.advance(initial(), turn(text="我家宝贝不吃辣"))
    assert accepted_without_supervisor["preview"]["changes"] == {"preferences": ["辣"]}
    service, _ = handler({"intent": "profile", "facts": [item]})
    accepted = service.advance(
        initial(), turn(text="我家宝贝不吃辣"), SupervisorReading(scope="family")
    )
    assert accepted["preview"]["changes"] == {"preferences": ["辣"]}

    service, _ = handler({"intent": "profile", "facts": [coriander()]})
    with pytest.raises(ValueError, match="FAMILY_SCOPE_UNCONFIRMED"):
        service.advance(
            initial(),
            turn(1, "记住：我们全家都不吃香菜"),
            SupervisorReading(scope="personal"),
        )


def test_preview_reaffirmation_repeats_preview_instead_of_reasking():
    """截图第 2 幕：预览已给出，用户又说一遍“我一家子都不吃”，不该再问范围。"""
    service, model = handler(
        {"intent": "profile", "facts": [coriander()]},
        {
            "intent": "profile",
            "facts": [],
            "question": {
                "key": "scope-again",
                "text": "是整家都不吃香菜，还是还包含别的食材？",
            },
        },
    )
    first = service.advance(initial(), turn(1, "记住：我们全家都不吃香菜"))
    assert first["next_action"] == "preview"
    second = service.advance(first, turn(2, "我一家子都不吃"))
    assert second["next_action"] == "preview" and second["pending_question"] is None
    assert second["preview"]["changes"] == {"excluded_foods": ["香菜"]}
    assert "以上内容与上一轮一致" in second["preview"]["preview_text"]
    assert second["preview_hint"]
    # 预览本身作为上下文交给模型，模型才可能知道“用户是在确认/重申”。
    assert "家庭画像待确认预览" in model.calls[1]["pending_preview"]


def test_same_question_key_is_only_asked_once():
    question = {"key": "taste", "text": "喜欢什么口味？", "optional": True}
    service, model = handler(
        {"intent": "profile", "question": question},
        {"intent": "clarify", "question": question},
    )
    first = service.advance(initial(), turn(1, "开始建档"))
    assert first["next_action"] == "ask" and first["asked_keys"] == ["taste"]
    second = service.advance(first, answer_to(first, 2, "嗯……再想想"))
    assert second["pending_question"] is None and second["next_action"] == "preview"
    assert len(model.calls) == 2


def test_unresolved_scope_question_is_not_asked_twice():
    service, _ = handler(
        {
            "intent": "profile",
            "facts": [{**fact(), "scope": "personal", "quote": "我喜欢清淡"}],
        },
        {"intent": "clarify", "answer": "我再想想"},
    )
    first = service.advance(initial(), turn(text="我喜欢清淡"))
    assert first["next_action"] == "ask"
    second = service.advance(first, answer_to(first, 2, "我再想想"))
    assert second["pending_question"] is None and second["next_action"] == "preview"
    assert "family_scope:f1" in second["preview"]["unknown_fields"]
    assert "家庭适用范围未确认" in second["preview"]["preview_text"]
