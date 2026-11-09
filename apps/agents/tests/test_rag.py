"""RAG 单元与子图集成测试：仅使用显式 fixture，不联网。"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from langchain_core.embeddings import Embeddings

from fridge_agents.analysis.rag.chain import FoodRagService
from fridge_agents.analysis.rag.embeddings import BailianEmbeddings
from fridge_agents.analysis.rag.ingest import build_index, load_corpus, split_sections
from fridge_agents.analysis.rag.retriever import FoodRetriever, applicability
from fridge_agents.analysis.rag.schemas import (
    Conditions, EmbeddingSpec, KnowledgeCorpus, RetrievalQuery, VectorEntry, VectorIndex,
)
from fridge_agents.errors import AgentFailure
from fridge_agents.vision.providers import ProviderReply

TEXT = "人工测试资料：仅在给定的冷藏与生熟条件都符合时，才允许引用本段；这不是实际食品保存建议。"


class FakeEmbeddings(Embeddings):
    def __init__(self):
        self.spec = EmbeddingSpec(provider="test", model="test-v1", dimensions=3, endpoint="test://local")
        self.document_calls = []
        self.query_calls = []

    def embed_documents(self, texts):
        self.document_calls.append(texts)
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, text):
        self.query_calls.append(text)
        return [1.0, 0.0, 0.0]


class FakeAnswer:
    def __init__(self, chunk_id="cooked-1", quote=TEXT, error=None):
        self.chunk_id, self.quote, self.error = chunk_id, quote, error
        self.calls = 0

    def generate(self, prompt):
        self.calls += 1
        if self.error:
            raise self.error
        content = json.dumps({"selections": [{"chunk_id": self.chunk_id, "quote": self.quote}]}, ensure_ascii=False)
        return ProviderReply(content, "test-answer", "test-reply", datetime.now(UTC))


def section(section_id="cooked", **conditions):
    return {"section_id": section_id, "title": "测试资料", "text": TEXT,
            "conditions": conditions,
            "source": {"source_id": "fixture-source", "title": "人工测试资料",
                       "url": "https://example.invalid/test", "version": "fixture-1", "locator": "test-section"}}


def corpus(*sections):
    return KnowledgeCorpus.model_validate({"mode": "fixture", "sections": list(sections)})


def index_for(workspace, *sections):
    embeddings = FakeEmbeddings()
    chunks = split_sections(corpus(*sections), workspace)
    index = VectorIndex(mode="fixture", embedding=embeddings.spec, corpus_sha256="0" * 64,
                        created_at=datetime.now(UTC), entries=[VectorEntry(chunk=c, vector=[1.0, 0.0, 0.0]) for c in chunks])
    return index, embeddings


def query(**changes):
    value = {"food_name": "鸡胸肉", "question": "如何保存？", "food_state": "cooked",
             "storage": "fridge", "temperature_c": "4", "opened": True}
    value.update(changes)
    return RetrievalQuery.model_validate(value)


def test_conditions_exclude_raw_before_similarity(workspace):
    index, emb = index_for(workspace,
        section("raw", food_names=["鸡胸肉"], food_state="raw"),
        section("cooked", food_names=["鸡胸肉"], food_state="cooked"))
    found = FoodRetriever(index, emb).search(query())
    assert [h.chunk.chunk_id for h in found.hits] == ["cooked-1"]
    assert len(emb.query_calls) == 1


@pytest.mark.parametrize("changes, expected", [
    ({"food_state": None}, "food_state"), ({"storage": None}, "storage"),
    ({"temperature_c": None}, "temperature_c"), ({"opened": None}, "opened"),
    ({"product_sku": None}, "product_sku"),
])
def test_missing_conditions_ask_without_paid_call(workspace, changes, expected):
    index, emb = index_for(workspace, section(food_names=["鸡胸肉"], food_state="cooked",
        storage="fridge", opened=True, product_sku="sku1", min_temperature_c="0", max_temperature_c="4"))
    provider = FakeAnswer()
    service = FoodRagService(FoodRetriever(index, emb), provider)
    result = service.invoke(query(product_sku="sku1", **changes) if "product_sku" not in changes else query(**changes))
    assert result.status == "needs_input"
    assert expected in result.missing_fields
    assert emb.query_calls == [] and provider.calls == 0


@pytest.mark.parametrize("changes", [{"storage": "freezer"}, {"temperature_c": "8"},
                                     {"opened": False}, {"product_sku": "other"}])
def test_conflicting_conditions_do_not_enter_evidence(workspace, changes):
    index, emb = index_for(workspace, section(food_names=["鸡胸肉"], food_state="cooked",
        storage="fridge", opened=True, product_sku="sku1", min_temperature_c="0", max_temperature_c="4"))
    values = {"product_sku": "sku1", **changes}
    provider = FakeAnswer()
    result = FoodRagService(FoodRetriever(index, emb), provider).invoke(query(**values))
    assert result.status == "no_evidence"
    assert emb.query_calls == [] and provider.calls == 0


def test_food_alias_and_distinct_food_not_conflated(workspace):
    index, emb = index_for(workspace, section(food_names=["番茄"]))
    retriever = FoodRetriever(index, emb)
    assert retriever.search(query(food_name="西红柿")).hits
    assert not retriever.search(query(food_name="番茄酱")).hits


def test_known_conflict_is_not_reported_as_missing():
    allowed, missing = applicability(Conditions(food_state="raw", storage="freezer"), query(food_state=None))
    assert not allowed and missing == []


def test_low_similarity_does_not_call_answer(workspace):
    index, emb = index_for(workspace, section())
    index.entries[0].vector = [0.0, 1.0, 0.0]
    provider = FakeAnswer()
    result = FoodRagService(FoodRetriever(index, emb), provider).invoke(query())
    assert result.status == "no_evidence" and provider.calls == 0


def test_citation_binds_actual_text_and_source(workspace):
    index, emb = index_for(workspace, section(food_names=["鸡胸肉"], food_state="cooked"))
    result = FoodRagService(FoodRetriever(index, emb), FakeAnswer()).invoke(query())
    assert result.status == "answered"
    assert result.citations[0].quote == TEXT
    assert result.citations[0].source.source_id == "fixture-source"
    assert result.generation_request_id == "test-reply"
    assert result.mode == "fixture"


@pytest.mark.parametrize("chunk_id,quote", [("invented-1", TEXT), ("cooked-1", "这是一段模型编造的保存说明，不在任何文档中。"),
                                          ("cooked-1", TEXT[7:])])
def test_hallucinated_or_partial_citation_rejected(workspace, chunk_id, quote):
    index, emb = index_for(workspace, section())
    result = FoodRagService(FoodRetriever(index, emb), FakeAnswer(chunk_id, quote)).invoke(query())
    assert result.status == "error"
    assert result.error.code == "UNSUPPORTED_CITATION"
    assert result.answer is None and result.citations == []


def test_provider_failure_not_absence_of_evidence(workspace):
    index, emb = index_for(workspace, section())
    result = FoodRagService(FoodRetriever(index, emb), FakeAnswer(error=AgentFailure("AUTH_FAILED", "认证失效"))).invoke(query())
    assert result.error.code == "AUTH_FAILED"


def test_encoding_change_requires_rebuild(workspace):
    index, emb = index_for(workspace, section())
    emb.spec = emb.spec.model_copy(update={"query_instruction": "different"})
    with pytest.raises(ValueError, match="重建"):
        FoodRetriever(index, emb)


def test_index_roundtrip_and_fixture_guard(workspace):
    emb = FakeEmbeddings()
    path = workspace.root / "index.json"
    data = corpus(section())
    build_index(data, workspace, emb, path)
    with pytest.raises(ValueError, match="测试索引"):
        FoodRetriever.load(workspace, path, emb)
    assert FoodRetriever.load(workspace, path, emb, allow_fixture=True).index.mode == "fixture"
    with pytest.raises(ValueError, match="已存在"):
        build_index(data, workspace, emb, path)
    assert len(emb.document_calls) == 1


def test_modified_index_text_requires_rebuild(workspace):
    emb = FakeEmbeddings()
    path = workspace.root / "index.json"
    build_index(corpus(section()), workspace, emb, path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["entries"][0]["chunk"]["text"] = "这是一段被误修改的索引正文，不应继续使用旧向量。"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="摘要不匹配"):
        FoodRetriever.load(workspace, path, emb, allow_fixture=True)


@pytest.mark.parametrize("bad", [True, float("inf"), float("nan")])
def test_index_rejects_nonfinite_or_boolean_vectors(workspace, bad):
    index, _ = index_for(workspace, section())
    raw = index.model_dump(mode="json")
    raw["entries"][0]["vector"][0] = bad
    with pytest.raises(ValueError):
        VectorIndex.model_validate(raw)


def test_text_path_cannot_escape_workspace(workspace):
    item = section()
    item.pop("text")
    item["text_path"] = "../outside.md"
    with pytest.raises(ValueError, match="工作区"):
        split_sections(corpus(item), workspace)


def test_index_cannot_overwrite_body(workspace):
    path = workspace.root / "body.json"
    path.write_text(TEXT, encoding="utf-8")
    item = section()
    item.pop("text")
    item["text_path"] = str(path)
    with pytest.raises(ValueError, match="原始文档"):
        build_index(corpus(item), workspace, FakeEmbeddings(), path, overwrite=True)
    assert path.read_text(encoding="utf-8") == TEXT


def test_paragraph_splitting_preserves_all_text_conditions(workspace):
    item = section(food_names=["鸡胸肉"], food_state="cooked")
    paragraphs = ["测试段落" * 20 + str(i) for i in range(3)]
    item["text"] = "\n\n".join(paragraphs)
    chunks = split_sections(corpus(item), workspace, max_chars=100)
    assert [c.text for c in chunks] == paragraphs
    assert all(c.conditions.food_state == "cooked" and c.source.locator == "test-section" for c in chunks)


def test_long_paragraph_is_not_silently_truncated(workspace):
    item = section()
    item["text"] = "长表格正文" * 300
    with pytest.raises(ValueError, match="静默截断"):
        split_sections(corpus(item), workspace)


def test_corpus_fixture_guard(workspace):
    path = workspace.root / "corpus.json"
    path.write_text(corpus(section()).model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="测试文档"):
        load_corpus(workspace, path)


class FakeConnection:
    def __init__(self):
        self.requests = []
        self.transform = lambda rows: rows

    def inspect(self):
        return {"endpoint": "https://test.example.invalid"}

    def call(self, action, **payload):
        self.requests.append((action, payload))
        rows = [{"text_index": i, "embedding": [float(i+1)] + [0.0] * 1023} for i in range(len(payload["texts"]))]
        return {"output": {"embeddings": self.transform(rows)}, "usage": {"total_tokens": 10}, "request_id": "fixture-id"}


def test_bailian_batch_role_and_order_validation():
    connection = FakeConnection()
    connection.transform = lambda rows: list(reversed(rows))
    emb = BailianEmbeddings(connection)
    vectors = emb.embed_documents([f"文本{i}" for i in range(41)])
    assert len(vectors) == 41
    assert vectors[0][0] == 1 and vectors[19][0] == 20
    assert [len(p["texts"]) for _, p in connection.requests] == [20, 20, 1]
    assert all(p["text_type"] == "document" and "instruct" not in p for _, p in connection.requests)
    emb.embed_query("食品保存查询")
    assert connection.requests[-1][1]["text_type"] == "query"
    assert connection.requests[-1][1]["instruct"] == emb.spec.query_instruction


@pytest.mark.parametrize("case", ["dimension", "zero", "nan", "duplicate", "missing"])
def test_bailian_invalid_vectors_rejected(case):
    connection = FakeConnection()
    def transform(rows):
        if case == "dimension": rows[0]["embedding"] = [1.0]
        if case == "zero": rows[0]["embedding"] = [0.0] * 1024
        if case == "nan": rows[0]["embedding"][0] = float("nan")
        if case == "duplicate": rows.append(rows[0])
        if case == "missing": rows.clear()
        return rows
    connection.transform = transform
    with pytest.raises(AgentFailure, match="维度或数值"):
        BailianEmbeddings(connection).embed_documents(["测试文本"])


def test_oversize_embedding_input_does_not_call_model():
    connection = FakeConnection()
    with pytest.raises(ValueError, match="4000"):
        BailianEmbeddings(connection).embed_query("文" * 4001)
    assert connection.requests == []


def test_analysis_subgraph_rag_does_not_change_nutrition(workspace, fixture_catalog, analysis_input):
    from fridge_agents.analysis.graph import build_analysis_agent
    from fridge_agents.analysis.tools import build_catalog_tools
    index, emb = index_for(workspace, section(food_names=["茄子"], food_state="raw"))
    service = FoodRagService(FoodRetriever(index, emb), FakeAnswer())
    state = build_analysis_agent(build_catalog_tools(fixture_catalog), service).invoke({"input": analysis_input})
    result = state["result"]
    assert str(result.nutrition_for_weight.energy_kcal) == "250.00"
    assert result.nutrition_for_weight.fiber_g is None
    assert result.rag.status == "answered"
    assert state["trace"][-1] == "retrieve_and_cite_guidance"


def test_fixture_rag_not_mixed_with_real_catalog(workspace):
    from fridge_agents.analysis.graph import build_analysis_agent
    from fridge_agents.analysis.schemas import Catalog
    from fridge_agents.analysis.tools import build_catalog_tools
    index, emb = index_for(workspace, section())
    with pytest.raises(ValueError, match="混用"):
        build_analysis_agent(build_catalog_tools(Catalog()), FoodRagService(FoodRetriever(index, emb), FakeAnswer()))
