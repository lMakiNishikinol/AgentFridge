"""③ 画像处理器验收：模型与网络全部用替身，不产生任何外部请求。"""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.health import (
    DEFAULT_MODEL,
    OUTPUT_RULE,
    DeepSeekChat,
    JsonChatModel,
    build_chat,
    build_health_handler,
)
from fridge_agents.orchestration.tools import PlanningResult, build_orchestration_tools
from fridge_agents.planning.models import HealthExtraction
from fridge_bridge.business import ContextResult
from fridge_bridge.runtime import PlannerRequest

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


@pytest.fixture
def request_():
    return PlannerRequest(
        request_id="request-health",
        task_id="task-health",
        invocation_id="planner-health",
        context_id="context-health",
        checkpoint_id="checkpoint-health",
        agent="main",
        route_id="0123abcd",
        thread_id="thread-health",
        query="以后海鲜过敏，全家少盐",
        execution_not_after=NOW + timedelta(hours=1),
        reply_deadline_at=NOW + timedelta(hours=2),
    )


def make_context(explicit):
    return ContextResult.model_validate(
        {
            "context_id": "context-health",
            "versions": {"inventory_version": 3, "profile_version": 2},
            "inventory": [],
            "profile": {"explicit": explicit, "inferred": []},
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )


@pytest.fixture
def context():
    """已有明确忌口与偏好的画像，用于冲突与覆盖检查。"""

    return make_context({"excluded_foods": ["花生"], "preferences": ["微辣"]})


@pytest.fixture
def blank_context():
    """MVP 默认画像：没有明确目标，统一数值目标留空。"""

    return make_context(None)


def structured_model(extraction):
    """固定返回指定提取结果的替身；同时核对节点只看到允许的数据。"""

    def model(schema, instruction, data):
        assert schema is HealthExtraction
        assert set(data) == {"query", "explicit_profile"}
        return schema.model_validate(extraction)

    return model


class FakeChat:
    """固定文本的对话替身，记录收到的提示词，便于断言不联网。"""

    def __init__(self, content):
        self.content = content
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.content


def test_draft_from_blank_profile_keeps_source(request_, blank_context):
    result = build_health_handler(
        structured_model(
            {
                "changes": {"excluded_foods": ["海鲜"], "preferences": ["少盐"]},
                "field_quotes": {
                    "excluded_foods": "海鲜过敏",
                    "preferences": "全家少盐",
                },
            }
        ),
        clock=lambda: NOW,
    )(request_, blank_context)

    proposal = result.proposal
    assert proposal.kind == "health"
    assert proposal.payload.changes.model_dump() == {
        "excluded_foods": ["海鲜"],
        "preferences": ["少盐"],
    }
    assert proposal.payload.source_text == request_.query
    assert proposal.payload.requires_user_confirmation is True
    assert proposal.expected_versions.profile_version == 2
    assert [(source.source_ref, source.kind) for source in proposal.sources] == [
        (request_.request_id, "user")
    ]


def test_draft_keeps_restated_existing_restriction(request_, context):
    query = "我和家里人都对花生和海鲜过敏"
    result = build_health_handler(
        structured_model(
            {
                "changes": {"excluded_foods": ["花生", "海鲜"]},
                "field_quotes": {"excluded_foods": "花生和海鲜过敏"},
            }
        ),
        clock=lambda: NOW,
    )(request_.model_copy(update={"query": query}), context)

    assert result.proposal.payload.changes.model_dump() == {
        "excluded_foods": ["花生", "海鲜"]
    }
    assert result.proposal.expected_versions.profile_version == 2


def test_follow_up_answer_is_drafted_from_merged_utterance(request_, blank_context):
    follow_up = request_.model_copy(
        update={
            "query": "以后海鲜过敏，全家少盐\n好的，主要是我和爱人",
            "reply_to_request_id": "request-health-previous",
        }
    )
    result = build_health_handler(
        structured_model(
            {
                "changes": {"excluded_foods": ["海鲜"]},
                "field_quotes": {"excluded_foods": "海鲜过敏"},
            }
        ),
        clock=lambda: NOW,
    )(follow_up, blank_context)

    assert result.proposal is not None
    assert set(result.proposal.payload.source_text.splitlines()) == {
        "以后海鲜过敏，全家少盐",
        "好的，主要是我和爱人",
    }
    assert result.proposal.sources[0].source_ref == request_.request_id


def test_missing_key_items_ask_instead_of_guessing(request_, blank_context):
    question = "建档还缺身高、体重和过敏情况，请补充；不想提供可跳过，个体目标保持未知。"
    result = build_health_handler(
        structured_model(
            {
                "missing_fields": ["height", "weight", "allergies"],
                "question": question,
            }
        ),
        clock=lambda: NOW,
    )(request_, blank_context)

    assert result.proposal is None and result.error is None
    assert result.reply == question
    assert result.missing_fields == ["height", "weight", "allergies"]


@pytest.mark.parametrize(
    "content",
    [
        "现在为你生成画像草稿。",  # 纯文本
        '```json\n{"missing_fields": []}\n```',  # Markdown 代码块
        '[{"missing_fields": []}]',  # 顶层不是对象
        '{"changes": {"favorite_color": ["蓝"]}}',  # 结构外字段
        '{"changes": ["海鲜"]}',  # 字段类型不符
    ],
)
def test_invalid_model_output_is_rejected(request_, blank_context, content):
    chat = FakeChat(content)
    result = build_health_handler(chat=chat, clock=lambda: NOW)(request_, blank_context)

    assert result.error.code == "HEALTH_EXTRACTION_FAILED"
    assert result.proposal is None and result.reply is None
    # 推理模型偶发输出不稳，允许一次重试；仍失败即如实报错，不做字段兜底。
    assert 1 <= len(chat.prompts) <= 2


def test_json_model_requires_exact_object():
    model = JsonChatModel(FakeChat('{"missing_fields": []}'))
    assert isinstance(model(HealthExtraction, "提取画像", {"query": "x"}), HealthExtraction)

    with pytest.raises(ValueError, match="JSON"):
        JsonChatModel(FakeChat("好的"))(HealthExtraction, "提取画像", {"query": "x"})
    with pytest.raises(ValueError, match="JSON 对象"):
        JsonChatModel(FakeChat("[]"))(HealthExtraction, "提取画像", {"query": "x"})


def test_json_model_sends_strict_json_rule():
    chat = FakeChat('{"missing_fields": []}')
    JsonChatModel(chat)(HealthExtraction, "提取画像", {"query": "海鲜过敏"})
    prompt = chat.prompts[0]
    assert prompt.startswith("提取画像")
    assert OUTPUT_RULE in prompt
    assert '{"query": "海鲜过敏"}' in prompt


def test_dropping_existing_restriction_asks_instead_of_overwriting(request_, context):
    query = "以后忌芝麻"
    result = build_health_handler(
        structured_model(
            {
                "changes": {"excluded_foods": ["芝麻"]},
                "field_quotes": {"excluded_foods": query},
            }
        ),
        clock=lambda: NOW,
    )(request_.model_copy(update={"query": query}), context)

    assert result.proposal is None and result.error is None
    assert result.missing_fields == ["excluded_foods"]
    assert "花生" in result.reply


def test_explicit_restriction_replacement_generates_draft(request_, context):
    query = "忌口改为芝麻"
    result = build_health_handler(
        structured_model(
            {
                "changes": {"excluded_foods": ["芝麻"]},
                "field_quotes": {"excluded_foods": query},
            }
        ),
        clock=lambda: NOW,
    )(request_.model_copy(update={"query": query}), context)

    assert result.proposal.payload.changes.model_dump() == {"excluded_foods": ["芝麻"]}


def test_target_number_outside_utterance_is_rejected(request_, context):
    query = "以后每天能量目标1800千卡，芝麻过敏"
    result = build_health_handler(
        structured_model(
            {
                "changes": {"energy_kcal_target": "2200"},
                "field_quotes": {"energy_kcal_target": "每天能量目标1800千卡"},
            }
        ),
        clock=lambda: NOW,
    )(request_.model_copy(update={"query": query}), context)

    assert result.proposal is None and result.error.code == "HEALTH_EVIDENCE_INVALID"


def test_restriction_without_quote_is_rejected(request_, blank_context):
    result = build_health_handler(
        structured_model({"changes": {"excluded_foods": ["海鲜"]}}),
        clock=lambda: NOW,
    )(request_, blank_context)

    assert result.proposal is None and result.error.code == "HEALTH_EVIDENCE_INVALID"


def test_restriction_outside_user_words_is_rejected(request_, blank_context):
    """模型凭空加的忌口没有原话引用，必须失败而不是进草稿。"""

    query = "以后对花生过敏"
    result = build_health_handler(
        structured_model(
            {
                "changes": {"excluded_foods": ["花生", "海鲜"]},
                "field_quotes": {"excluded_foods": query},
            }
        ),
        clock=lambda: NOW,
    )(request_.model_copy(update={"query": query}), blank_context)

    assert result.proposal is None and result.error.code == "HEALTH_EVIDENCE_INVALID"


def test_env_binding_requires_key_without_leaking_it():
    with pytest.raises(AgentFailure) as missing:
        build_chat({})
    assert missing.value.detail.code == "MODEL_KEY_MISSING"

    chat = build_chat(
        {
            "DEEPSEEK_API_KEY": "sk-secret-value",
            "DEEPSEEK_MODEL": "deepseek-chat",
            "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1/",
        }
    )
    assert chat.model == "deepseek-chat"
    assert chat.endpoint == "https://api.deepseek.com/v1/chat/completions"
    assert "sk-secret-value" not in repr(chat)


def test_default_model_is_deepseek_flash():
    assert DEFAULT_MODEL == "deepseek-flash"
    assert build_chat({"DEEPSEEK_API_KEY": "sk-test"}).model == DEFAULT_MODEL


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "INVALID_MODEL_REQUEST"),
        (401, "AUTH_FAILED"),
        (402, "QUOTA_EXCEEDED"),
        (403, "ACCESS_DENIED"),
        (404, "MODEL_NOT_AVAILABLE"),
        (422, "INVALID_MODEL_REQUEST"),
        (429, "RATE_LIMITED"),
        (500, "MODEL_UPSTREAM_ERROR"),
        (503, "MODEL_UPSTREAM_ERROR"),
    ],
)
def test_deepseek_status_errors_are_mapped(status, code):
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(status, json={"error": {"message": "upstream"}})
        )
    )
    chat = DeepSeekChat("https://api.deepseek.com/v1", "sk-test", client=client)

    with pytest.raises(AgentFailure) as failure:
        chat("提示词")
    assert failure.value.detail.code == code


def test_deepseek_timeout_is_reported_separately():
    def handler(request):
        raise httpx.ConnectTimeout("timeout", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    chat = DeepSeekChat("https://api.deepseek.com/v1", "sk-test", client=client)

    with pytest.raises(AgentFailure) as failure:
        chat("提示词")
    assert failure.value.detail.code == "MODEL_TIMEOUT"


def test_deepseek_model_alias_is_not_a_failure(request_, blank_context):
    """DeepSeek 会把请求别名映射成别的 model 值，不能因此判失败。"""

    def handler(request):
        body = json.loads(request.content)
        assert request.headers["authorization"] == "Bearer sk-test"
        assert body["model"] == "deepseek-chat"
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [
                    {
                        "message": {
                            "content": '{"changes": {"excluded_foods": ["海鲜"]},'
                            ' "field_quotes": {"excluded_foods": "海鲜过敏"}}'
                        }
                    }
                ],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    handler_ = build_health_handler(
        chat=DeepSeekChat(
            "https://api.deepseek.com/v1", "sk-test", model="deepseek-chat", client=client
        ),
        clock=lambda: NOW,
    )
    result = handler_(request_, blank_context)

    assert result.proposal.kind == "health"
    assert result.proposal.payload.changes.model_dump() == {"excluded_foods": ["海鲜"]}


def test_handler_plugs_into_orchestration_tool(request_, blank_context):
    handler = build_health_handler(
        structured_model(
            {
                "changes": {"preferences": ["少盐"]},
                "field_quotes": {"preferences": "全家少盐"},
            }
        ),
        clock=lambda: NOW,
    )
    tools = build_orchestration_tools(None, None, health_handler=handler)

    result = PlanningResult.model_validate(
        tools.health.invoke({"request": request_, "context": blank_context})
    )
    assert "health" in tools.enabled
    assert result.proposal.kind == "health"
