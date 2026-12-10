"""⑤ 真实模型提取、T07 写回适配与过期只对账的离线验收。

全部用例不联网：模型连接用替身或 httpx.MockTransport，工具出网用假 transport。
"""

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from fridge_bridge.business import InferencePayload
from fridge_bridge.runtime import NightRequest
from langchain_core.runnables import RunnableLambda

from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.transport.adapters import ToolExecutor
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.night_model import (
    PROMPT_EVIDENCE_HEADER,
    DeepSeekChat,
    build_chat,
    build_model_extractor,
    build_prompt,
)
from fridge_agents.orchestration.night_writeback import (
    NightCommitTarget,
    build_commit_night,
    build_reconcile_night,
)
from fridge_agents.orchestration.preferences import (
    NightEvidence,
    NightEvidenceBatch,
    PreferenceConfig,
    TextEvidence,
    build_night_handler,
)
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import build_orchestration_tools

EVIDENCE_IDS = ["event-1", "event-2", "event-3", "event-4"]
PAYLOAD_HASH = "0123456789abcdef" * 4


# ---------------------------------------------------------------- 固定样例


class FakeChat:
    """模型连接替身：提示词进、文本出，并记录收到的提示词。"""

    def __init__(self, content: str):
        self.content = content
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.content


def model_output(items) -> str:
    return json.dumps({"items": items}, ensure_ascii=False)


def signal(evidence_id: str, value: str = "清蒸", stance: str = "support") -> dict:
    return {
        "evidence_id": evidence_id,
        "key": "cooking_preference",
        "value": value,
        "stance": stance,
    }


@pytest.fixture
def night_request():
    return NightRequest(
        request_id="night-request",
        task_id="night-task",
        invocation_id="night-invocation",
        context_id="context-1",
        execution_not_after="2026-11-18T12:00:00+08:00",
        reply_deadline_at="2026-11-18T12:01:00+08:00",
        batch_id="night-batch-1",
        expected_profile_version=2,
        evidence_refs=EVIDENCE_IDS,
        checkpoint_id="checkpoint-1",
    )


@pytest.fixture
def evidence_batch(night_request):
    """四天窗口内两条自然日的强证据，足以形成一项推测（未成熟降权）。"""

    return NightEvidenceBatch(
        batch_id=night_request.batch_id,
        context_id=night_request.context_id,
        expected_profile_version=night_request.expected_profile_version,
        window_start="2026-11-10T20:00:00+08:00",
        window_end="2026-11-17T20:00:00+08:00",
        evidence=[
            NightEvidence(
                evidence_id="event-1",
                kind="recipe_eaten",
                occurred_at="2026-11-16T19:00:00+08:00",
                version=1,
                feedback_text="清蒸鲈鱼很好吃，下次还想吃",
            ),
            NightEvidence(
                evidence_id="event-2",
                kind="evaluation",
                occurred_at="2026-11-16T20:30:00+08:00",
                version=1,
                feedback_text="口味再清淡一点更好",
            ),
            NightEvidence(
                evidence_id="event-3",
                kind="recipe_prepared",
                occurred_at="2026-11-17T12:00:00+08:00",
                version=1,
                feedback_text="中午清蒸了鲈鱼",
            ),
            NightEvidence(
                evidence_id="event-4",
                kind="evaluation",
                occurred_at="2026-11-17T19:00:00+08:00",
                version=1,
                feedback_text="还是很喜欢清蒸这种做法",
            ),
        ],
    )


@pytest.fixture
def texts(evidence_batch):
    return tuple(
        TextEvidence(
            evidence_id=item.evidence_id,
            kind=item.kind,
            occurred_at=item.occurred_at,
            text=item.feedback_text,
        )
        for item in evidence_batch.evidence
    )


@pytest.fixture
def inference():
    return InferencePayload(
        summary="倾向清蒸",
        evidence_ids=["event-1", "event-2"],
        inferred_updates=[
            {"key": "cooking_preference", "value": "清蒸", "evidence_ids": ["event-1"]}
        ],
    )


@pytest.fixture
def target():
    return NightCommitTarget(
        result_ref="inference-draft", expected_proposal_version=1, payload_hash=PAYLOAD_HASH
    )


def committed(night_request, target, outcome="changed"):
    return {
        "ok": True,
        "request_id": night_request.request_id,
        "error": None,
        "data": {
            "result_ref": target.result_ref,
            "batch_id": night_request.batch_id,
            "outcome": outcome,
            "profile_version": night_request.expected_profile_version
            + (outcome == "changed"),
        },
    }


# ------------------------------------------------- ① 提取器正常输出与严格校验


def test_extractor_returns_validated_preferences(texts):
    chat = FakeChat(model_output([signal("event-1"), signal("event-3", stance="oppose")]))
    extractor = build_model_extractor(chat)

    result = extractor(texts)

    assert [(item.evidence_id, item.key, item.value, item.stance) for item in result] == [
        ("event-1", "cooking_preference", "清蒸", "support"),
        ("event-3", "cooking_preference", "清蒸", "oppose"),
    ]
    assert extractor.discarded == 0
    prompt = chat.prompts[0]
    assert prompt == build_prompt(texts)
    payload = json.loads(prompt.split(PROMPT_EVIDENCE_HEADER, 1)[1])
    assert [item["evidence_id"] for item in payload] == EVIDENCE_IDS
    # 只外发最小自由文本，不带家庭、上下文或版本。
    assert set(payload[0]) == {"evidence_id", "kind", "text"}
    assert "context-1" not in prompt
    assert "evidence_id 必须原样取自输入" in prompt


def test_extractor_skips_model_when_no_text():
    chat = FakeChat(model_output([]))

    assert build_model_extractor(chat)(()) == ()
    assert chat.prompts == []


@pytest.mark.parametrize(
    "content",
    [
        "偏好是清淡",  # 不是 JSON
        "[]",  # 是 JSON 但不是约定对象
        '{"items":[{"evidence_id":"event-1","key":"allergy","value":"花生"}]}',  # key 越界
        '{"items":[{"evidence_id":"event-1","key":"food_preference","value":"清淡","confidence":0.9}]}',
        '{"items":[{"evidence_id":"event-1","key":"food_preference"}]}',  # 缺 value
        '{"items":[{"evidence_id":"event-1","key":"food_preference","value":"清淡","stance":"confirmed"}]}',
    ],
)
def test_extractor_rejects_non_strict_json(texts, content):
    with pytest.raises(AgentFailure) as failed:
        build_model_extractor(FakeChat(content))(texts)
    assert failed.value.detail.code == "NIGHT_MODEL_OUTPUT_INVALID"


def test_extractor_accepts_code_fence_wrapped_object(texts):
    chat = FakeChat("```json\n" + model_output([signal("event-1")]) + "\n```")

    assert [item.evidence_id for item in build_model_extractor(chat)(texts)] == ["event-1"]


# --------------------------------------- ② 越界引用被丢弃并计数，超半直接失败


def test_out_of_batch_references_are_dropped_and_counted(texts):
    extractor = build_model_extractor(
        FakeChat(model_output([signal("event-1"), signal("event-404")]))
    )

    result = extractor(texts)

    assert [item.evidence_id for item in result] == ["event-1"]
    assert extractor.discarded == 1


def test_majority_out_of_batch_references_fail(texts, night_request, evidence_batch):
    extractor = build_model_extractor(
        FakeChat(
            model_output([signal("event-1"), signal("event-404"), signal("event-405")])
        )
    )

    with pytest.raises(AgentFailure) as failed:
        extractor(texts)
    assert failed.value.detail.code == "NIGHT_MODEL_EVIDENCE_INVALID"
    assert extractor.discarded == 2
    # 该失败经 handler 变成可识别失败回执，而不是静默丢弃后继续形成推测。
    receipt = build_night_handler(
        lambda _: evidence_batch,
        model_extractor=extractor,
        clock=lambda: datetime.fromisoformat("2026-11-18T00:00:00+08:00"),
    )(night_request)
    assert receipt.inference is None
    assert receipt.error.code == "NIGHT_MODEL_EVIDENCE_INVALID"


def test_model_failure_becomes_agent_failure(texts):
    class BrokenChat:
        def __call__(self, prompt):
            raise TimeoutError("private response detail")

    with pytest.raises(AgentFailure) as failed:
        build_model_extractor(BrokenChat())(texts)
    assert failed.value.detail.code == "NIGHT_MODEL_PROVIDER_FAILED"
    assert "private" not in failed.value.detail.message


def test_deepseek_chat_uses_openai_compatible_endpoint(texts):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                # 服务端别名映射：请求 deepseek-chat 也可能返回 deepseek-flash。
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"content": model_output([signal("event-1")])},
                    }
                ],
            },
        )

    chat = DeepSeekChat(
        "https://api.deepseek.com/v1",
        "sk-offline",
        model="deepseek-chat",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    result = build_model_extractor(chat)(texts)

    assert seen["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-offline"
    assert seen["body"]["model"] == "deepseek-chat"
    assert seen["body"]["stream"] is False
    assert seen["body"]["messages"][0]["role"] == "user"
    assert len(result) == 1


def test_deepseek_chat_reports_http_status_without_leaking_body():
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "invalid key sk-offline"}})

    chat = DeepSeekChat(
        "https://api.deepseek.com/v1",
        "sk-offline",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(AgentFailure) as failed:
        chat("任何提示词")
    assert failed.value.detail.code == "AUTH_FAILED"
    assert "sk-offline" not in failed.value.detail.message


def test_build_chat_reads_environment_and_fails_closed():
    with pytest.raises(AgentFailure) as failed:
        build_chat({})
    assert failed.value.detail.code == "NIGHT_MODEL_CONFIG_INVALID"

    chat = build_chat(
        {"DEEPSEEK_API_KEY": "sk-offline", "DEEPSEEK_MODEL": "deepseek-chat"}
    )
    assert chat.model == "deepseek-chat"
    assert chat.endpoint == "https://api.deepseek.com/v1/chat/completions"


# --------------------------------------------------------- ③ T07 写回成功


def test_commit_writes_profile_and_reports_outcome(night_request, inference, target, tmp_path):
    sent = []

    def transport(name, call):
        sent.append((name, call))
        return committed(night_request, target)

    executor = ToolExecutor(
        tmp_path / "operations", night_request.request_id, night_request.context_id, transport
    )

    response = build_commit_night(executor, target)(night_request, inference)

    assert response.state == "succeeded"
    assert response.result_ref == target.result_ref
    assert "已变更" in response.reply and "1项" in response.reply
    assert len(sent) == 1
    name, call = sent[0]
    assert name == "fridge_profile_commit"
    assert call.business == {
        "result_ref": target.result_ref,
        "expected_proposal_version": 1,
        "payload_hash": PAYLOAD_HASH,
        "batch_id": night_request.batch_id,
        "expected_profile_version": night_request.expected_profile_version,
    }
    # 写工具必须有稳定 operation_id，未知结果才能沿原操作对账。
    assert call.operation_id is not None


def test_commit_rejects_executor_bound_to_other_request(night_request, inference, target, tmp_path):
    executor = ToolExecutor(tmp_path / "operations", "other-request", "context-1", lambda *_: {})

    with pytest.raises(ValueError, match="执行器与本批请求不匹配"):
        build_commit_night(executor, target)(night_request, inference)


# --------------------------------------------- ④ 写回未知 → 沿原操作标识对账


def test_unknown_commit_keeps_outcome_unknown_then_reconciles(
    night_request, inference, target, tmp_path
):
    sent = []

    def transport(name, call):
        sent.append(call)
        raise httpx.ReadTimeout("首次写回回执丢失")

    operations = tmp_path / "operations"
    executor = ToolExecutor(
        operations, night_request.request_id, night_request.context_id, transport
    )

    first = build_commit_night(executor, target)(night_request, inference)

    assert first.state == "failed"
    assert first.error.code == "OUTCOME_UNKNOWN"
    assert len(sent) == 1

    reconciled = []

    def reconcile(name, call):
        reconciled.append(call)
        return committed(night_request, target)

    recovering = ToolExecutor(
        operations,
        night_request.request_id,
        night_request.context_id,
        transport,
        reconcile=reconcile,
    )

    second = build_reconcile_night(recovering, target)(night_request, inference)

    assert second.state == "succeeded"
    assert len(sent) == 1  # 没有重发写回
    assert reconciled and reconciled[0] == sent[0]


# ----------------------------------------------- ⑤ 过期批次只做只读对账


def test_reconcile_only_never_sends_without_checkpoint(night_request, inference, target, tmp_path):
    sent = []

    def transport(name, call):
        sent.append(call)
        raise AssertionError("只读对账不得发送写回")

    executor = ToolExecutor(
        tmp_path / "operations", night_request.request_id, night_request.context_id, transport
    )

    response = build_reconcile_night(executor, target)(night_request, inference)

    assert response.state == "failed"
    assert response.error.code == "OUTCOME_UNKNOWN"
    assert sent == []


def test_expired_pending_batch_only_reconciles(
    night_request, evidence_batch, target, tmp_path
):
    now = [datetime.fromisoformat("2026-11-18T00:00:00+08:00")]
    sent, reconciled = [], []

    def transport(name, call):
        sent.append(call)
        raise httpx.ReadTimeout("回执丢失")

    def reconcile(name, call):
        reconciled.append(call)
        return committed(night_request, target)

    def executor_for(request):
        return ToolExecutor(
            tmp_path / "operations",
            request.request_id,
            request.context_id,
            transport,
            reconcile=reconcile,
        )

    extractor = build_model_extractor(
        FakeChat(
            model_output(
                [
                    signal("event-1"),
                    signal("event-2", value="清淡"),
                    signal("event-3"),
                    signal("event-4"),
                ]
            )
        )
    )
    handler = build_night_handler(
        lambda _: evidence_batch,
        model_extractor=extractor,
        clock=lambda: datetime.fromisoformat("2026-11-18T00:00:00+08:00"),
        # 两天有效日的真实批次在未成熟降权下不足以形成候选；本用例验证过期重放
        # 只对账，故显式取未成熟权重 1，让写回路径真的被走到。
        config=PreferenceConfig(immature_weight=1),
    )
    unused = RunnableLambda(lambda _: None)
    runtime = AgentRuntime(
        build_orchestration_tools(unused, unused, night_handler=handler),
        checkpointer=FileCheckpointSaver(tmp_path / "checkpoints"),
        commit_night=build_commit_night(executor_for, target),
        reconcile_night=build_reconcile_night(executor_for, target),
        clock=lambda: now[0],
    )

    first = runtime.night(night_request)

    assert first.error.code == "OUTCOME_UNKNOWN"
    assert len(sent) == 1

    # 同一批次过期后重放：只能对账，不得再次发送写回。
    now[0] = night_request.execution_not_after
    second = runtime.night(night_request)

    assert second.state == "succeeded"
    assert len(sent) == 1
    assert len(reconciled) == 1
    assert reconciled[0] == sent[0]
    assert second.request_id == night_request.request_id


# ----------------------------------------------- 本地一次性触发脚本（离线冒烟）


def test_run_once_script_reads_json_batch(tmp_path):
    packet = {
        "requests": [
            {
                "request_id": "request-script",
                "task_id": "task-script",
                "invocation_id": "invocation-script",
                "context_id": "context-1",
                "execution_not_after": "2099-01-01T00:00:00+08:00",
                "reply_deadline_at": "2099-01-01T00:01:00+08:00",
                "batch_id": "batch-script",
                "expected_profile_version": 0,
                "evidence_refs": ["event-1"],
                "checkpoint_id": "checkpoint-script",
            }
        ],
        "batches": [
            {
                "batch_id": "batch-script",
                "context_id": "context-1",
                "expected_profile_version": 0,
                "window_start": "2026-11-10T00:00:00+08:00",
                "window_end": "2026-11-17T00:00:00+08:00",
                "evidence": [
                    {
                        "evidence_id": "event-1",
                        "kind": "recipe_accepted",
                        "occurred_at": "2026-11-16T19:00:00+08:00",
                        "version": 0,
                    }
                ],
            }
        ],
    }
    evidence_file = tmp_path / "evidence.json"
    evidence_file.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "DEEPSEEK_API_KEY"}
    env["PYTHONUTF8"] = "1"
    script = Path(__file__).resolve().parents[1] / "scripts" / "night_run_once.py"

    completed = subprocess.run(
        [sys.executable, str(script), str(evidence_file), "--state-dir", str(tmp_path / "state")],
        cwd=tmp_path,
        env=env,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=180,
    )

    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    # 未配置密钥时脚本如实标注模型未接入，不冒充已接真实模型。
    assert report["mode"]["model"] == "disabled"
    assert report["mode"]["writeback"] == "disabled"
    assert report["results"][0]["response"]["state"] == "succeeded"
    assert "无偏好变更" in report["results"][0]["response"]["reply"]
