"""RAG 回答生成的 DeepSeek 提供方：全部用 httpx.MockTransport，不联网。

覆盖点：正常返回与请求形状、状态码映射、超时单独错误码、别名模型不被判失败、
缺密钥 fail-closed，以及切换点只按 RAG_ANSWER_PROVIDER 决定（不会悄悄回退百炼）。
向量化仍走百炼替身，本文件不触碰索引与 `RAG_EMBEDDING_*`。
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from langchain_core.embeddings import Embeddings
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompt_values import ChatPromptValue

from fridge_agents.analysis.rag.chain import (
    ANSWER_PROVIDER_ENV,
    BailianAnswerProvider,
    DeepSeekAnswerProvider,
    FoodRagService,
    answer_provider,
)
from fridge_agents.analysis.rag.ingest import split_sections
from fridge_agents.analysis.rag.retriever import FoodRetriever
from fridge_agents.analysis.rag.schemas import (
    EmbeddingSpec, KnowledgeCorpus, RetrievalQuery, VectorEntry, VectorIndex,
)
from fridge_agents.errors import AgentFailure

BASE_URL = "https://api.deepseek.com/v1"
TEXT = "人工测试资料：仅在给定的冷藏与生熟条件都符合时，才允许引用本段；这不是实际食品保存建议。"


def prompt_value() -> ChatPromptValue:
    return ChatPromptValue(messages=[SystemMessage(content="只输出 JSON。"), HumanMessage(content="鸡胸肉如何保存？")])


def completion(content: str = '{"selections": []}', model: str = "deepseek-flash",
               request_id: str = "resp-1", usage: dict | None = None) -> dict:
    return {
        "id": request_id,
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content}}],
        "usage": usage or {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


def client_for(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class DummyConnection:
    """百炼连接占位：回答生成不经过它，只为验证显式回退分支。"""


def test_deepseek_answer_returns_reply_and_records_usage():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=completion("你好"))

    provider = DeepSeekAnswerProvider(BASE_URL, "sk-test", client=client_for(handler))
    reply = provider.generate(prompt_value())

    assert (reply.content, reply.model, reply.request_id) == ("你好", "deepseek-flash", "resp-1")
    assert seen["url"] == BASE_URL + "/chat/completions"
    assert seen["authorization"] == "Bearer sk-test"
    assert seen["body"]["model"] == "deepseek-flash"
    assert seen["body"]["temperature"] == 0.1
    assert seen["body"]["stream"] is False
    assert [message["role"] for message in seen["body"]["messages"]] == ["system", "user"]
    # calls 记录沿用原实现，供 CLI 的 generation_calls 用量统计读取。
    assert provider.calls == [{"request_id": "resp-1", "model": "deepseek-flash",
                               "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}}]


def test_deepseek_keeps_configured_model_but_accepts_alias_response():
    """请求 deepseek-chat、返回 deepseek-flash：服务端别名映射，不得判失败。"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["model"] == "deepseek-chat"
        return httpx.Response(200, json=completion("别名结果", model="deepseek-flash"))

    provider = DeepSeekAnswerProvider(BASE_URL, "sk-test", model="deepseek-chat", client=client_for(handler))
    reply = provider.generate(prompt_value())

    assert reply.content == "别名结果"
    assert reply.model == "deepseek-flash"
    assert provider.calls[0]["model"] == "deepseek-flash"


def test_deepseek_rejects_blank_model_but_not_different_model():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=completion(model=""))

    provider = DeepSeekAnswerProvider(BASE_URL, "sk-test", client=client_for(handler))
    with pytest.raises(AgentFailure) as failure:
        provider.generate(prompt_value())
    assert failure.value.detail.code == "INVALID_PROVIDER_RESPONSE"
    assert provider.calls == []


@pytest.mark.parametrize(("status", "code"), [
    (400, "INVALID_MODEL_REQUEST"),
    (401, "AUTH_FAILED"),
    (402, "QUOTA_EXCEEDED"),
    (403, "ACCESS_DENIED"),
    (404, "MODEL_NOT_AVAILABLE"),
    (422, "INVALID_MODEL_REQUEST"),
    (429, "RATE_LIMITED"),
    (500, "MODEL_UPSTREAM_ERROR"),
    (503, "MODEL_UPSTREAM_ERROR"),
])
def test_deepseek_status_errors_are_mapped_without_leaking_body(status, code):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "sk-leak-should-not-appear"}})

    provider = DeepSeekAnswerProvider(BASE_URL, "sk-test", client=client_for(handler))
    with pytest.raises(AgentFailure) as failure:
        provider.generate(prompt_value())
    assert failure.value.detail.code == code
    assert "sk-leak-should-not-appear" not in failure.value.detail.message
    assert provider.calls == []


def test_deepseek_timeout_is_reported_separately():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout", request=request)

    provider = DeepSeekAnswerProvider(BASE_URL, "sk-test", client=client_for(handler))
    with pytest.raises(AgentFailure) as failure:
        provider.generate(prompt_value())
    assert failure.value.detail.code == "MODEL_TIMEOUT"
    assert provider.calls == []


def test_deepseek_missing_key_fails_closed_without_network():
    called = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不期望被调用
        called.append(request)
        return httpx.Response(200, json=completion())

    with pytest.raises(AgentFailure) as failure:
        DeepSeekAnswerProvider.from_env({}, client=client_for(handler))
    assert failure.value.detail.code == "RAG_ANSWER_KEY_MISSING"
    assert called == []

    with pytest.raises(AgentFailure) as blank:
        DeepSeekAnswerProvider(BASE_URL, "   ")
    assert blank.value.detail.code == "RAG_ANSWER_KEY_MISSING"


def test_answer_provider_defaults_to_deepseek_and_reads_env():
    provider = answer_provider({"DEEPSEEK_API_KEY": "sk-test"})
    assert isinstance(provider, DeepSeekAnswerProvider)
    assert provider.model == "deepseek-flash"
    assert provider.endpoint == BASE_URL + "/chat/completions"

    custom = answer_provider({"DEEPSEEK_API_KEY": "sk-test", "DEEPSEEK_MODEL": "deepseek-chat",
                              "DEEPSEEK_BASE_URL": BASE_URL + "/", "DEEPSEEK_TIMEOUT": "30"})
    assert custom.model == "deepseek-chat"
    assert custom.timeout == 30.0


def test_missing_key_never_falls_back_to_bailian():
    """默认是 deepseek：缺密钥必须失败，不能拿百炼连接顶上。"""

    with pytest.raises(AgentFailure) as failure:
        answer_provider({}, connection=DummyConnection())
    assert failure.value.detail.code == "RAG_ANSWER_KEY_MISSING"


def test_bailian_is_explicit_opt_in_and_needs_connection():
    connection = DummyConnection()
    provider = answer_provider({ANSWER_PROVIDER_ENV: "bailian"}, connection=connection)
    assert isinstance(provider, BailianAnswerProvider) and provider.connection is connection

    with pytest.raises(AgentFailure) as failure:
        answer_provider({ANSWER_PROVIDER_ENV: "bailian"})
    assert failure.value.detail.code == "RAG_ANSWER_CONFIG_INVALID"


@pytest.mark.parametrize("name", ["qwen", "deepseek-chat", "DeepSeek-Chat", "deepseek-v3"])
def test_unknown_provider_name_is_rejected(name):
    with pytest.raises(AgentFailure) as failure:
        answer_provider({ANSWER_PROVIDER_ENV: name, "DEEPSEEK_API_KEY": "sk-test"})
    assert failure.value.detail.code == "RAG_ANSWER_CONFIG_INVALID"


@pytest.mark.parametrize("raw", ["abc", "0", "-1"])
def test_bad_timeout_is_rejected(raw):
    with pytest.raises(AgentFailure) as failure:
        answer_provider({"DEEPSEEK_API_KEY": "sk-test", "DEEPSEEK_TIMEOUT": raw})
    assert failure.value.detail.code == "RAG_ANSWER_CONFIG_INVALID"


# ---------------------------------------------------------------- 与 FoodRagService 的接线


class FakeEmbeddings(Embeddings):
    """向量化替身：证明换回答模型不影响嵌入路径。"""

    def __init__(self):
        self.spec = EmbeddingSpec(provider="test", model="test-v1", dimensions=3, endpoint="test://local")
        self.document_calls, self.query_calls = [], []

    def embed_documents(self, texts):
        self.document_calls.append(texts)
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, text):
        self.query_calls.append(text)
        return [1.0, 0.0, 0.0]


def section(section_id="cooked", **conditions):
    return {"section_id": section_id, "title": "测试资料", "text": TEXT, "conditions": conditions,
            "source": {"source_id": "fixture-source", "title": "人工测试资料",
                       "url": "https://example.invalid/test", "version": "fixture-1", "locator": "test-section"}}


def index_for(workspace, *sections):
    embeddings = FakeEmbeddings()
    chunks = split_sections(KnowledgeCorpus.model_validate({"mode": "fixture", "sections": list(sections)}),
                            workspace)
    index = VectorIndex(mode="fixture", embedding=embeddings.spec, corpus_sha256="0" * 64,
                        created_at=datetime.now(UTC),
                        entries=[VectorEntry(chunk=c, vector=[1.0, 0.0, 0.0]) for c in chunks])
    return index, embeddings


def test_food_rag_service_answers_through_deepseek(workspace):
    index, embeddings = index_for(workspace, section(food_names=["鸡胸肉"], food_state="cooked"))

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "鸡胸肉" in json.dumps(body, ensure_ascii=False)
        return httpx.Response(200, json=completion(
            json.dumps({"selections": [{"chunk_id": "cooked-1", "quote": TEXT}]}, ensure_ascii=False)))

    provider = DeepSeekAnswerProvider(BASE_URL, "sk-test", client=client_for(handler))
    query = RetrievalQuery.model_validate({"food_name": "鸡胸肉", "question": "如何保存？", "food_state": "cooked",
                                           "storage": "fridge", "temperature_c": "4", "opened": True})
    result = FoodRagService(FoodRetriever(index, embeddings), provider).invoke(query)

    assert result.status == "answered"
    assert result.generation_model == "deepseek-flash"
    assert result.generation_request_id == "resp-1"
    assert result.citations[0].quote == TEXT
    assert provider.calls[0]["model"] == "deepseek-flash"
    # 嵌入仍在替身上执行，说明只换了回答生成。
    assert embeddings.query_calls


def test_food_rag_service_reports_deepseek_auth_failure_as_error(workspace):
    index, embeddings = index_for(workspace, section(food_names=["鸡胸肉"], food_state="cooked"))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    provider = DeepSeekAnswerProvider(BASE_URL, "sk-test", client=client_for(handler))
    query = RetrievalQuery.model_validate({"food_name": "鸡胸肉", "question": "如何保存？", "food_state": "cooked",
                                           "storage": "fridge", "temperature_c": "4", "opened": True})
    result = FoodRagService(FoodRetriever(index, embeddings), provider).invoke(query)

    assert result.status == "error"
    assert result.error.code == "AUTH_FAILED"
    assert result.answer is None and result.citations == []


# ---------------------------------------------------------------- 两个装配点的切换接线


class StubIndex:
    mode = "live"


def _patch_rag_sources(monkeypatch):
    """把百炼连接、嵌入与索引加载换成替身；只保留回答模型的真实装配逻辑。"""
    from fridge_agents.analysis.rag import embeddings as embeddings_module
    from fridge_agents.analysis.rag import retriever as retriever_module
    from fridge_agents.analysis.rag import transport as transport_module

    monkeypatch.delenv("RAG_ANSWER_PROVIDER", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(transport_module, "BailianConnection", lambda *args, **kwargs: DummyConnection())
    monkeypatch.setattr(embeddings_module, "BailianEmbeddings", lambda *args, **kwargs: object())
    monkeypatch.setattr(
        retriever_module.FoodRetriever, "load",
        classmethod(lambda cls, *args, **kwargs: type("StubRetriever", (), {"index": StubIndex()})()))


def test_cli_assembly_switches_answer_provider_explicitly(workspace, monkeypatch):
    from argparse import Namespace

    from fridge_agents import cli

    _patch_rag_sources(monkeypatch)
    args = Namespace(rag_index=Path("index.json"), allow_fixture=False)

    with pytest.raises(AgentFailure) as missing:
        cli.make_rag_service(args, workspace)
    assert missing.value.detail.code == "RAG_ANSWER_KEY_MISSING"

    monkeypatch.setenv("RAG_ANSWER_PROVIDER", "bailian")
    assert isinstance(cli.make_rag_service(args, workspace).provider, BailianAnswerProvider)

    monkeypatch.delenv("RAG_ANSWER_PROVIDER")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    assert isinstance(cli.make_rag_service(args, workspace).provider, DeepSeekAnswerProvider)


def test_deploy_assembly_switches_answer_provider_explicitly(workspace, monkeypatch):
    from fridge_agents.deploy import factory
    from fridge_agents.deploy.media import MediaPolicy
    from fridge_agents.deploy.settings import ModelSettings, RagSettings, Settings

    _patch_rag_sources(monkeypatch)
    monkeypatch.setattr(factory, "BailianHttpConnection", lambda *args, **kwargs: object())
    settings = Settings(
        workspace=workspace.root, catalog=Path("catalog.json"),
        checkpoint_dir=Path("checkpoints"), tool_state_dir=Path("tools"),
        model=ModelSettings(base_url="https://dashscope.aliyuncs.com", api_key="sk-bailian"),
        media=MediaPolicy(directory=workspace.root, allowed_hosts=("myhuaweicloud.com",)),
        identity_field="x-agentarts-app-key",
        rag=RagSettings(base_url="https://rag.invalid", api_token="t" * 40, index_path=Path("index.json")),
    )

    with pytest.raises(AgentFailure) as missing:
        factory._rag_service(settings, workspace)
    assert missing.value.detail.code == "RAG_ANSWER_KEY_MISSING"

    monkeypatch.setenv("RAG_ANSWER_PROVIDER", "bailian")
    assert isinstance(factory._rag_service(settings, workspace).provider, BailianAnswerProvider)

    monkeypatch.delenv("RAG_ANSWER_PROVIDER")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    assert isinstance(factory._rag_service(settings, workspace).provider, DeepSeekAnswerProvider)

