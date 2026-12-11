"""③④⑤ 运行时装配开关的离线验证。

每个开关都必须显式打开才接线；未打开时保持原有 `CONTRACT_NOT_ENABLED` / `None`。
全部用例不联网：模型调用一律替身，MCP 端点只做配置校验，不发起请求。
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from fridge_agents.deploy import factory
from fridge_agents.deploy.settings import Settings, SettingsError
from fridge_agents.orchestration.preferences import NightEvidence, NightEvidenceBatch
from fridge_bridge.runtime import NightRequest

AGENTS_ROOT = Path(__file__).resolve().parents[1]
MODEL_URL = "https://dashscope.aliyuncs.com"
DIGEST = "a" * 64
SEARCH_URL = "https://rag.example.com/v1/recipes/search"
MCP_ENDPOINT = "https://mcp.example.com/mcp"

# 这些开关可能从开发机环境泄漏进来，每个用例先清空再按需打开。
SWITCHES = (
    "AGENTFRIDGE_HEALTH_ENABLED",
    "AGENTFRIDGE_NIGHT_ENABLED",
    "AGENTFRIDGE_NIGHT_ADAPTER",
    "AGENTFRIDGE_NIGHT_COMMIT_TARGET",
    "AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER",
    "AGENTFRIDGE_MEAL_SERVICES",
    "AGENTFRIDGE_NIGHT_ADAPTER",
    "AGENTFRIDGE_QUERY_ENABLED",
    "AGENTFRIDGE_REGISTRY_FACTORY",
    "AGENTFRIDGE_MCP_ENDPOINT",
    "AGENTFRIDGE_MCP_TOKEN",
    "AGENTFRIDGE_MCP_PROTOCOL_VERSION",
    "AGENTFRIDGE_RECIPE_SEARCH_URL",
    "AGENTFRIDGE_RECIPE_SEARCH_TOKEN",
    "AGENTFRIDGE_RAG_URL",
    "AGENTFRIDGE_RAG_INDEX",
    "RAG_API_TOKEN",
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_MODEL",
    "DEEPSEEK_TIMEOUT",
)

NIGHT_TARGET = {
    "result_ref": "proposal-1",
    "expected_proposal_version": 3,
    "payload_hash": DIGEST,
    "mcp_endpoint": MCP_ENDPOINT,
    "mcp_token": "mcp-unit-test-token",
    "mcp_protocol_version": "2025-06-18",
}

MCP_ENV = {
    "AGENTFRIDGE_MCP_ENDPOINT": MCP_ENDPOINT,
    "AGENTFRIDGE_MCP_TOKEN": "mcp-unit-test-token",
    "AGENTFRIDGE_MCP_PROTOCOL_VERSION": "2025-06-18",
}

OCCURRED_AT = datetime.fromisoformat("2026-11-01T20:00:00+08:00")


def set_env(monkeypatch, **overrides) -> None:
    """把装配所需环境写进 os.environ；Settings 与零参注入器都从同一处读取。"""
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)
    env = {
        "AGENTFRIDGE_WORKSPACE": str(AGENTS_ROOT),
        "AGENTFRIDGE_CHECKPOINT_DIR": str(AGENTS_ROOT / ".local/deploy-wiring/checkpoints"),
        "AGENTFRIDGE_TOOL_STATE_DIR": str(AGENTS_ROOT / ".local/deploy-wiring/tools"),
        "AGENTFRIDGE_MODEL_BASE_URL": MODEL_URL,
        "AGENTFRIDGE_MODEL_API_KEY": "sk-unit-test",
        "AGENTFRIDGE_IDENTITY_FIELD": "x-agentarts-app-key",
        "AGENTFRIDGE_DEV_REGISTRY": json.dumps(
            {
                "app-1": {
                    "household_id": "hh-1",
                    "context_id": "ctx-1",
                    "entries": ["R01", "R02", "resume", "night"],
                }
            }
        ),
        # 普通查询默认装配：模型与 MCP 是工厂的最小可用配置。
        "DEEPSEEK_API_KEY": "sk-deepseek-test",
        **MCP_ENV,
    }
    env.update(overrides)
    for key, value in env.items():
        if value is not None:
            monkeypatch.setenv(key, value)


def planner_request() -> dict:
    return {
        "request_id": "req-1",
        "task_id": "task-1",
        "invocation_id": "inv-1",
        "context_id": "ctx-1",
        "execution_not_after": "2099-12-01T01:00:00+08:00",
        "reply_deadline_at": "2099-12-01T01:05:00+08:00",
        "agent": "main",
        "route_id": "0a1b2c3d",
        "thread_id": "thread-1",
        "checkpoint_id": "checkpoint-1",
        "query": "把妈妈的忌口改成不吃海鲜",
    }


def night_request() -> dict:
    return {
        "request_id": "night-request",
        "task_id": "night-task",
        "invocation_id": "night-invocation",
        "context_id": "hh-1",
        "execution_not_after": "2099-12-01T01:00:00+08:00",
        "reply_deadline_at": "2099-12-01T01:05:00+08:00",
        "batch_id": "night-batch",
        "expected_profile_version": 5,
        "evidence_refs": ["evidence-1"],
        "checkpoint_id": "night-checkpoint",
    }


def evidence_batch() -> NightEvidenceBatch:
    return NightEvidenceBatch(
        batch_id="night-batch",
        context_id="hh-1",
        expected_profile_version=5,
        window_start=OCCURRED_AT - timedelta(minutes=1),
        window_end=OCCURRED_AT + timedelta(minutes=1),
        evidence=[
            NightEvidence(
                evidence_id="evidence-1",
                kind="evaluation",
                occurred_at=OCCURRED_AT,
                version=1,
                feedback_text="这次太咸了，下次清淡一点",
            )
        ],
    )


# --- ① 默认全关 ---------------------------------------------------------------


def test_defaults_keep_contract_not_enabled(monkeypatch):
    set_env(monkeypatch)
    settings = Settings.from_env()
    runtime, _ = factory.build(settings)

    assert sorted(runtime.tools.enabled) == ["analyze", "recognize"]
    assert settings.entry_flags["health"] is False
    assert settings.entry_flags["night"] is False
    assert settings.entry_flags["meal"] is False
    assert runtime.commit_night is None and runtime.reconcile_night is None

    blocked = runtime.tools.health.invoke({"request": planner_request(), "context": None})
    assert blocked.error.code == "CONTRACT_NOT_ENABLED"


# --- ② ③ 健康画像开关 ---------------------------------------------------------


def test_health_switch_injects_handler(monkeypatch):
    set_env(monkeypatch, AGENTFRIDGE_HEALTH_ENABLED="1", DEEPSEEK_API_KEY="sk-deepseek-test")
    settings = Settings.from_env()
    runtime, _ = factory.build(settings)

    assert settings.entry_flags["health"] is True
    assert "health" in runtime.tools.enabled
    # 未开启的子智能体不受影响。
    assert "night" not in runtime.tools.enabled


# --- ④ 饮食建议注入 meal_graph ------------------------------------------------


def test_meal_services_inject_meal_graph(monkeypatch):
    set_env(
        monkeypatch,
        AGENTFRIDGE_MEAL_SERVICES="fridge_agents.orchestration.meal_local:build_meal_services",
        AGENTFRIDGE_RECIPE_SEARCH_URL=SEARCH_URL,
        AGENTFRIDGE_RECIPE_SEARCH_TOKEN="rag-unit-test-token",
        DEEPSEEK_API_KEY="sk-deepseek-test",
        **MCP_ENV,
    )
    captured: dict = {}
    real_services = factory.MainServices

    def spy(**kwargs):
        captured.update(kwargs)
        return real_services(**kwargs)

    monkeypatch.setattr(factory, "MainServices", spy)
    factory.build(Settings.from_env())

    meal_graph = captured.get("meal_graph")
    assert meal_graph is not None
    assert hasattr(meal_graph, "invoke")
    # 主图在 meal 路由上要求检索依赖判定非空，否则直接抛错。
    retrieval = captured.get("retrieval")
    assert retrieval is not None
    assert retrieval(None).mode == "dependent"


# --- 普通查询：默认装配 / 关闭开关 / 缺配置 fail-closed --------------------------


def capture_services(monkeypatch) -> dict:
    """截获工厂传给 MainServices 的实参，用来确认 query_handler 的装配结果。"""
    captured: dict = {}
    build_services = factory.MainServices

    def spy(**kwargs):
        captured.update(kwargs)
        return build_services(**kwargs)

    monkeypatch.setattr(factory, "MainServices", spy)
    return captured


def test_query_handler_is_wired_by_default(monkeypatch):
    captured = capture_services(monkeypatch)
    set_env(monkeypatch)
    factory.build(Settings.from_env())
    assert callable(captured["query_handler"])


def test_query_switch_off_keeps_the_fixed_clarification(monkeypatch):
    captured = capture_services(monkeypatch)
    set_env(monkeypatch, AGENTFRIDGE_QUERY_ENABLED="0")
    factory.build(Settings.from_env())
    assert captured["query_handler"] is None


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"DEEPSEEK_API_KEY": None}, "MODEL_KEY_MISSING"),
        ({"AGENTFRIDGE_MCP_ENDPOINT": None}, "AGENTFRIDGE_MCP_ENDPOINT"),
    ],
)
def test_query_handler_requires_model_and_mcp_at_startup(monkeypatch, overrides, match):
    """缺模型密钥或 MCP 端点在启动阶段失败，不留到首轮调用。"""
    set_env(monkeypatch, **overrides)
    with pytest.raises(SettingsError, match=match):
        factory.build(Settings.from_env())


# --- ⑤ 夜间偏好开关 -----------------------------------------------------------


def test_night_enabled_without_commit_target_keeps_writeback_off(monkeypatch):
    """④ 开启 night 但没配 commit target：写回保持 None，模型提取仍然接通。"""
    prompts: list[str] = []

    def stub_chat(prompt: str) -> str:
        prompts.append(prompt)
        return '{"items": []}'

    set_env(
        monkeypatch,
        AGENTFRIDGE_NIGHT_ENABLED="1",
        AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER="tests:stub_provider",
        DEEPSEEK_API_KEY="sk-deepseek-test",
    )
    monkeypatch.setattr("fridge_agents.orchestration.night_model.build_chat", lambda: stub_chat)
    # 证据读取按“零参工厂 → provider 可调用对象”注入，与 meal_services/review_adapter 同口径。
    monkeypatch.setattr(factory, "instantiate", lambda _target: (lambda _request: evidence_batch()))
    runtime, _ = factory.build(Settings.from_env())

    assert "night" in runtime.tools.enabled
    assert runtime.commit_night is None and runtime.reconcile_night is None

    result = runtime.tools.night.invoke({"request": night_request()})
    assert prompts, "夜间模型提取器未被调用"
    assert result.error is None or result.error.code != "CONTRACT_NOT_ENABLED"


def test_night_writeback_needs_night_and_reviewer_grants(monkeypatch):
    """⑤ 写回按批走 T02→T04→T05→T07：night 与 reviewer 两套 grant 齐备才装配。"""
    set_env(
        monkeypatch,
        AGENTFRIDGE_NIGHT_ENABLED="1",
        AGENTFRIDGE_NIGHT_MCP_TOKEN="night-unit-test-token",
        AGENTFRIDGE_REVIEW_MCP_TOKEN="review-unit-test-token",
        AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER="tests:stub_provider",
        DEEPSEEK_API_KEY="sk-deepseek-test",
    )
    monkeypatch.setattr(
        factory, "instantiate", lambda _target: (lambda _request: evidence_batch())
    )
    settings = Settings.from_env()
    runtime, _ = factory.build(settings)

    assert settings.entry_flags["night_writeback"] is True
    assert callable(runtime.commit_night) and callable(runtime.reconcile_night)


# --- ⑤ 配置非法 fail-closed ---------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"AGENTFRIDGE_HEALTH_ENABLED": "maybe"}, "HEALTH_ENABLED"),
        ({"AGENTFRIDGE_NIGHT_ENABLED": "2"}, "NIGHT_ENABLED"),
        ({"AGENTFRIDGE_NIGHT_ENABLED": "1", "AGENTFRIDGE_NIGHT_COMMIT_TARGET": "not-json"}, "JSON"),
        (
            {
                "AGENTFRIDGE_NIGHT_ENABLED": "1",
                "AGENTFRIDGE_NIGHT_COMMIT_TARGET": json.dumps({"result_ref": "proposal-1"}),
            },
            "缺少",
        ),
        (
            {
                "AGENTFRIDGE_NIGHT_ENABLED": "1",
                "AGENTFRIDGE_NIGHT_COMMIT_TARGET": json.dumps(
                    {**NIGHT_TARGET, "payload_hash": "zz"}
                ),
            },
            "payload_hash",
        ),
        (
            {
                "AGENTFRIDGE_NIGHT_ENABLED": "1",
                "AGENTFRIDGE_NIGHT_COMMIT_TARGET": json.dumps({**NIGHT_TARGET, "extra": 1}),
            },
            "未知字段",
        ),
        ({"AGENTFRIDGE_NIGHT_COMMIT_TARGET": json.dumps(NIGHT_TARGET)}, "NIGHT_ENABLED=1"),
        (
            {
                "AGENTFRIDGE_NIGHT_ENABLED": "1",
                "AGENTFRIDGE_NIGHT_ADAPTER": "fridge_agents.orchestration.preferences:night_adapter",
            },
            "只能选一个",
        ),
    ],
)
def test_invalid_configuration_fails_closed(monkeypatch, overrides, match):
    set_env(monkeypatch, DEEPSEEK_API_KEY="sk-deepseek-test", **overrides)
    with pytest.raises(SettingsError, match=match):
        Settings.from_env()


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"AGENTFRIDGE_HEALTH_ENABLED": "1"}, "健康画像处理器构造失败"),
        ({"AGENTFRIDGE_NIGHT_ENABLED": "1"}, "夜间偏好模型构造失败"),
    ],
)
def test_missing_model_key_fails_closed_at_startup(monkeypatch, overrides, match):
    """开关打开但没有 DEEPSEEK_API_KEY：启动即失败，不留到首轮调用。"""
    set_env(monkeypatch, DEEPSEEK_API_KEY=None, **overrides)
    settings = Settings.from_env()
    with pytest.raises(SettingsError, match=match):
        factory.build(settings)
