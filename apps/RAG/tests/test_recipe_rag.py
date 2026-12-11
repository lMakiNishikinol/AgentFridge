from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import os
import uuid

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from fridge_bridge.nutrition_rag import NutritionIdentity
import httpx
from markdown_it import MarkdownIt
from pydantic import SecretStr, ValidationError
import pytest

from recipe_rag.api import create_app
from recipe_rag.config import Settings
from recipe_rag.crawler import PublicPages, canonical_url, crawl, extract_recipe, markdown_materials, SITES
from recipe_rag.migration import export_snapshot, import_snapshot, validate_snapshot
from recipe_rag.models import Recipe, RecipeDocument, RagError, SearchData, SearchRequest, digest
from recipe_rag.nutrition import NutritionIndex
from recipe_rag.providers import Embeddings, Summarizer, validate_vector
from recipe_rag.store import RecipeStore, open_milvus
import init_env
import recipe_rag.config as rag_config


def test_moved_project_refuses_new_credentials_when_legacy_env_exists(tmp_path, monkeypatch):
    current = tmp_path / "apps" / "RAG"
    legacy = tmp_path / "RAG"
    current.mkdir(parents=True)
    legacy.mkdir()
    (current / ".env.example").write_text("RAG_API_TOKEN=GENERATE_API_TOKEN\n", encoding="utf-8")
    (legacy / ".env").write_text("existing secret", encoding="utf-8")
    monkeypatch.setattr(init_env, "__file__", str(current / "init_env.py"))
    with pytest.raises(SystemExit, match="Existing RAG/.env"):
        init_env.main()
    assert not (current / ".env").exists()
    assert (legacy / ".env").read_text(encoding="utf-8") == "existing secret"


def test_moved_project_refuses_to_silently_use_empty_data(tmp_path, monkeypatch):
    current = tmp_path / "apps" / "RAG"
    (tmp_path / "RAG" / "data").mkdir(parents=True)
    current.mkdir(parents=True)
    monkeypatch.setattr(rag_config, "ROOT", current)
    # Constructing a value object does not inspect the live machine filesystem.
    assert Settings(data_dir=current / "data").data_dir == current / "data"
    monkeypatch.setenv("RAG_DATA_DIR", str(current / "data"))
    monkeypatch.delenv("AGENTFRIDGE_MODEL_SETTINGS_URL", raising=False)
    with pytest.raises(ValueError, match="Existing RAG/data"):
        Settings.from_env()
    explicit = tmp_path / "RAG" / "data"
    monkeypatch.setenv("RAG_DATA_DIR", str(explicit))
    assert Settings.from_env().data_dir == explicit



MARKDOWN = """# 蒜香土豆的做法

蒜香、清淡。

## 必备原料和工具
* 土豆
* 蒜

## 计算
按 1 人份：
* 土豆 200 克
* 蒜 2 瓣

## 操作
1. 土豆切块，蒜切末。
2. 加热 10 分钟。
   * 保留此处备注。

## 附加内容
* 不要烧焦。
"""


@pytest.fixture
def raw():
    return extract_recipe("howtocook", "https://raw.githubusercontent.com/Anduin2017/HowToCook/master/dishes/test.md",
                          BeautifulSoup(MarkdownIt().render(MARKDOWN), "html.parser"))


@pytest.fixture
def document(raw):
    recipe = Recipe.model_validate({**raw.recipe.model_dump(), "preference": ["garlicky", "mild"]})
    return RecipeDocument(recipe_id=raw.recipe_id, source=raw.source, recipe=recipe, summary_model="deepseek-flash",
                          summarized_at=datetime.now(UTC), content_hash=digest(recipe.model_dump(mode="json")))


def test_markdown_preserves_quantities_notes_and_public_five_keys(raw):
    assert set(raw.recipe.model_dump()) == {"cuisine", "name", "materials", "step", "preference"}
    assert raw.recipe.name == "蒜香土豆"
    assert raw.recipe.materials[0].model_dump() == {"name": "土豆", "amount": "200 克"}
    assert "10 分钟" in raw.recipe.step[-1]
    assert "保留此处备注" in raw.recipe.step[-1]
    assert raw.recipe.cuisine is None
    assert raw.recipe_id == hashlib.sha256(str(raw.source.url).encode()).hexdigest()
    assert canonical_url("https://raw.githubusercontent.com/a/蒜.md?raw=1#x").endswith("/%E8%92%9C.md")


def test_grouped_ingredients_and_chinese_quantities():
    rows = markdown_materials(["包菜 半 颗", "盐 2 g、生抽 15 ml、老抽 10 ml", "葱 半 根、蒜瓣 2 片、干辣椒 5 根", "大蒜四五瓣、小米辣一两根"])
    assert [(r.name, r.amount) for r in rows] == [("包菜", "半 颗"), ("盐", "2 g"), ("生抽", "15 ml"), ("老抽", "10 ml"), ("葱", "半 根"), ("蒜瓣", "2 片"), ("干辣椒", "5 根"), ("大蒜", "四五瓣"), ("小米辣", "一两根")]
    rows = markdown_materials(["调一个灵魂料汁儿 生抽 5g 蚝油 5g 盐、糖 5g"])
    assert [(r.name, r.amount) for r in rows] == [("生抽", "5g"), ("蚝油", "5g"), ("盐、糖", "5g")]


def test_recipe_contract_rejects_new_labels_duplicates_extra_keys(raw):
    value = raw.recipe.model_dump()
    for changed in ({"preference": ["healthy"]}, {"preference": ["mild", "mild"]}, {"calories": 10}):
        with pytest.raises(ValidationError):
            Recipe.model_validate({**value, **changed})
    with pytest.raises(ValidationError):
        SearchRequest(query="x", top_k=True)


def test_jsonld_and_site_adapters_keep_materials_steps():
    html = '<script type="application/ld+json">' + json.dumps({"@graph": [{"@type": "Recipe", "name": "汤", "recipeCuisine": "家常菜", "recipeIngredient": ["水 100ml"], "recipeInstructions": {"@type": "HowToStep", "text": "煮 10 分钟"}}]}, ensure_ascii=False) + "</script>"
    raw = extract_recipe("douguo", "https://www.douguo.com/cookbook/1.html", BeautifulSoup(html, "html.parser"))
    assert raw.recipe.step == ["煮 10 分钟"]
    assert raw.recipe.cuisine == "家常菜"
    html = '<h1>炒蛋</h1><div class="particulars"><ul class="recipeCategory_sub_R"><li><span class="category_s1">鸡蛋</span><span class="category_s2">2个</span></li></ul></div><div class="recipeStep_word">2个鸡蛋炒熟</div>'
    raw = extract_recipe("meishichina", "https://home.meishichina.com/recipe-1.html", BeautifulSoup(html, "html.parser"))
    assert raw.recipe.materials[0].amount == "2个"
    assert raw.recipe.step == ["2个鸡蛋炒熟"]


def test_robots_denies_before_recipe_fetch_and_rejects_foreign_hosts():
    seen = []
    def respond(request):
        seen.append(request.url.path)
        return httpx.Response(200, text="User-agent: *\nDisallow: /cookbook/", request=request)
    pages = PublicPages(httpx.Client(transport=httpx.MockTransport(respond)))
    try:
        with pytest.raises(RagError, match="exclude"):
            pages.get("https://www.douguo.com/cookbook/1.html")
        assert seen == ["/robots.txt"]
        with pytest.raises(RagError, match="outside"):
            pages.get("https://example.com/recipe")
    finally:
        pages.close()


def test_crawl_stops_site_when_blocked(tmp_path):
    class Pages:
        calls = []
        def get(self, url):
            self.calls.append(url)
            if url == SITES["douguo"][0]:
                return BeautifulSoup(''.join(f'<a href="/cookbook/{i}.html">recipe</a>' for i in range(5)), "html.parser")
            raise RagError("SOURCE_ACCESS_BLOCKED", "blocked")
        def close(self):
            pass
    pages = Pages()
    report = crawl(["douguo"], 3, tmp_path / "raw.jsonl", pages=pages)
    assert report["collected"] == 0
    assert len(pages.calls) == 2
    assert not (tmp_path / "raw.jsonl").exists()


def test_summary_rejects_changed_source_facts(raw, tmp_path):
    calls = []
    def respond(request):
        calls.append(request)
        altered = raw.recipe.model_dump(mode="json")
        altered["step"] = ["煮 1 分钟"]
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(altered)}}]})
    provider = Summarizer(Settings(data_dir=tmp_path, deepseek_api_key=SecretStr("test")), httpx.Client(transport=httpx.MockTransport(respond)))
    try:
        with pytest.raises(RagError, match="source-fact"):
            provider.summarize(raw)
        assert len(calls) == 2
    finally:
        provider.close()


def test_embeddings_reorders_cache_and_checks_finite_dimensions(tmp_path):
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0., 1., 0.]}, {"index": 0, "embedding": [1., 0., 0.]}]})
    provider = Embeddings(Settings(data_dir=tmp_path, embedding_dim=3, bailian_api_key=SecretStr("test")), httpx.Client(transport=httpx.MockTransport(respond)))
    try:
        expected = [[1., 0., 0.], [0., 1., 0.]]
        assert provider.encode(["one", "two"]) == expected
        assert provider.encode(["one", "two"]) == expected
        assert len(calls) == 1
        for vector in ([0., 0., 0.], [True, 1., 0.], [float("nan"), 1., 0.], [1., 0.]):
            with pytest.raises(RagError):
                validate_vector(vector, 3)
    finally:
        provider.close()


def test_auth_error_envelope_and_typed_agent2_client(tmp_path):
    from recipe_rag.agent2 import RecipeRagClient
    class Service:
        calls = 0
        def __init__(self, settings):
            self.settings = settings
        def close(self):
            pass
        def ready(self):
            return {"rows": 0}
        def search(self, request):
            Service.calls += 1
            return SearchData(items=[], embedding_model="text-embedding-v4", embedding_profile=self.settings.embedding_profile)
    settings = Settings(data_dir=tmp_path, api_token=SecretStr("a" * 32))
    with TestClient(create_app(settings, Service)) as client:
        assert client.get("/health/live").status_code == 200
        response = client.post("/v1/recipes/search", json={"query": "secret-input"})
        assert response.status_code == 401 and Service.calls == 0
        assert response.json()["error"]["code"] == "UNAUTHORIZED"
        headers = {"Authorization": "Bearer " + "a" * 32}
        response = client.post("/v1/recipes/search", json={"query": "secret-input", "top_k": 999}, headers=headers)
        assert response.status_code == 422 and "secret-input" not in response.text
        adapter = RecipeRagClient("http://testserver", "a" * 32, client=client)
        assert adapter.search("蒜香土豆", preference=["garlicky"]).items == []
        assert Service.calls == 1


def test_real_milvus_persistence_filters_profile_guard_and_snapshot(tmp_path, document):
    settings = Settings(data_dir=tmp_path, milvus_uri=str(tmp_path / "source.db"), embedding_dim=3)
    store = RecipeStore(settings)
    try:
        store.upsert(document, [1., 0., 0.])
        store.upsert(document, [1., 0., 0.])
        assert store.count() == 1
    finally:
        store.close()
    store = RecipeStore(settings)
    try:
        assert store.count() == 1
        found = store.search(SearchRequest(query="蒜香", preference=["garlicky", "mild"], preference_match="all"), [1., 0., 0.])
        assert len(found.items) == 1 and found.items[0].recipe == document.recipe
        assert store.search(SearchRequest(query="辣", preference=["spicy"]), [1., 0., 0.]).items == []
        assert store.search(SearchRequest(query="x", cuisine='" or recipe_id != "'), [1., 0., 0.]).items == []
    finally:
        store.close()
    with pytest.raises(RagError, match="profile"):
        RecipeStore(settings.model_copy(update={"embedding_revision": "changed"}))
    snapshot = tmp_path / "snapshot.jsonl"
    assert export_snapshot(settings, snapshot)["exported"] == 1
    target = settings.model_copy(update={"milvus_uri": str(tmp_path / "target.db")})
    assert import_snapshot(target, snapshot)["rows"] == 1
    assert import_snapshot(target, snapshot)["rows"] == 1
    truncated = tmp_path / "truncated.jsonl"
    truncated.write_text('\n'.join(snapshot.read_text(encoding="utf-8").splitlines()[:-1])+'\n', encoding="utf-8")
    with truncated.open(encoding="utf-8") as stream, pytest.raises(RagError, match="incomplete"):
        validate_snapshot(settings, stream)


def test_nutrition_search_scopes_catalog_and_food_state(tmp_path, monkeypatch):
    class EmbeddingsStub:
        def encode(self, texts, cache=True):
            return [[1.0, 0.0, 0.0] for _ in texts]

        def close(self):
            pass

    settings = Settings(data_dir=tmp_path, milvus_uri=str(tmp_path / "nutrition.db"),
                        embedding_dim=3, api_token=SecretStr("a" * 32))
    records = [
        NutritionIdentity(record_id="broccoli_raw", food_name="西兰花", food_state="raw"),
        NutritionIdentity(record_id="broccoli_cooked", food_name="水煮西兰花", food_state="cooked"),
    ]
    milvus = open_milvus(settings)
    try:
        index = NutritionIndex(settings, milvus)
        index.ensure_schema(create=True)
        imported = index.import_catalog(records, EmbeddingsStub())
        assert index.import_catalog(records, EmbeddingsStub()) == imported
        index.import_catalog(records[1:], EmbeddingsStub())
    finally:
        milvus.close()

    monkeypatch.setattr("recipe_rag.service.Embeddings", lambda *args, **kwargs: EmbeddingsStub())
    headers = {"Authorization": "Bearer " + "a" * 32}
    body = {"query": "水煮西兰花", "food_state": "cooked",
            "catalog_id": imported["catalog_id"], "catalog_size": 2}
    with TestClient(create_app(settings)) as client:
        endpoint = "/v1/nutrition/search"
        assert client.post(endpoint, json=body).status_code == 401
        response = client.post(endpoint, headers=headers, json=body)
        assert response.status_code == 200
        assert [hit["record_id"] for hit in response.json()["data"]] == ["broccoli_cooked"]
        mismatch = client.post(endpoint, headers=headers, json={**body, "catalog_size": 3})
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "NUTRITION_CATALOG_MISMATCH"


@pytest.mark.skipif(os.getenv("RAG_RUN_SERVER_TESTS") != "1", reason="Explicit local Docker Milvus test")
def test_standalone_server_roundtrip_and_snapshot(tmp_path, document):
    settings = Settings.from_env().model_copy(update={"data_dir": tmp_path, "database": "agentfridge_rag_validation", "collection": "test_recipe_" + uuid.uuid4().hex, "embedding_dim": 3})
    store = RecipeStore(settings)
    try:
        store.upsert(document, [1., 0., 0.])
        assert store.count() == 1
        assert len(store.search(SearchRequest(query="蒜香", preference=["mild", "garlicky"], preference_match="all"), [1., 0., 0.]).items) == 1
        snapshot = tmp_path / "server.jsonl"
        assert export_snapshot(settings, snapshot)["exported"] == 1
        assert import_snapshot(settings, snapshot)["rows"] == 1
    finally:
        store.client.drop_collection(settings.collection)
        store.close()


# ---------------------------------------------------------------- retrieval card
def test_search_card_is_a_readable_line_without_steps(document):
    recipe = document.recipe
    assert recipe.search_card() == "菜名：蒜香土豆；菜系：家常；口味：蒜香/清淡；主料：土豆、蒜"
    assert recipe.embedding_text() == recipe.search_card()
    for step in recipe.step:
        assert step not in recipe.search_card()
    wide = recipe.model_copy(update={"materials": [recipe.materials[0]] * 12})
    assert wide.search_card().count("、") == 7  # first eight materials only
    assert Recipe.model_validate(recipe.model_dump()).search_card() == recipe.search_card()


# ---------------------------------------------------------------- two-stage gate
def _search_hits(document):
    from recipe_rag.models import SearchHit
    recipe = document.recipe
    return [
        SearchHit(recipe_id=hashlib.sha256(name.encode()).hexdigest(), recipe=recipe, source=document.source, score=score)
        for name, score in (("first", 0.90), ("second", 0.80), ("third", 0.70))
    ]


class _StoreStub:
    def __init__(self, hits, settings):
        self.hits, self.settings = hits, settings
        self.limits = []

    def search(self, request, vector, limit=None):
        self.limits.append(limit)
        return SearchData(items=list(self.hits), embedding_model=self.settings.embedding_model,
                          embedding_profile=self.settings.embedding_profile)


class _EmbeddingsStub:
    def encode(self, texts, cache=True):
        return [[1.0, 0.0, 0.0] for _ in texts]


class _RerankerStub:
    def __init__(self, scores=None, error=None):
        self.scores, self.error, self.calls = scores, error, 0

    def score(self, query, documents):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.scores


def _service(settings, hits, reranker):
    from recipe_rag.service import RetrievalService
    service = RetrievalService.__new__(RetrievalService)
    service.settings, service.store = settings, _StoreStub(hits, settings)
    service.embeddings, service.reranker = _EmbeddingsStub(), reranker
    return service


def test_service_reranks_before_top_k_and_recalls_deeper(tmp_path, document):
    settings = Settings(data_dir=tmp_path, recall_k=20)
    hits = _search_hits(document)
    reranker = _RerankerStub(scores=[0.21, 0.88, 0.40])
    data = _service(settings, hits, reranker).search(SearchRequest(query="蒜香", top_k=2))
    assert [item.recipe_id for item in data.items] == [hits[1].recipe_id, hits[2].recipe_id]
    assert data.retrieval.reranked and not data.retrieval.rejected and not data.retrieval.degraded
    assert data.retrieval.top_score == 0.88 and data.retrieval.threshold == settings.min_relevance
    assert data.retrieval.recall_k == 20 and data.retrieval.recalled == 3


def test_service_rejects_below_relevance_and_keeps_vector_score(document, tmp_path):
    settings = Settings(data_dir=tmp_path)
    hits = _search_hits(document)
    data = _service(settings, hits, _RerankerStub(scores=[0.10, 0.04, 0.02])).search(
        SearchRequest(query="术后流食", min_relevance=0.20))
    assert data.items == []
    assert data.retrieval.rejected and data.retrieval.reranked
    # score keeps its cosine meaning; the ordering is the reranker's job
    ordered = _service(settings, hits, _RerankerStub(scores=[0.21, 0.88, 0.40])).search(
        SearchRequest(query="蒜香", min_relevance=0.0))
    assert [item.score for item in ordered.items] == [0.80, 0.70, 0.90]


def test_service_degrades_to_vector_order_when_reranker_fails(tmp_path, document):
    settings = Settings(data_dir=tmp_path)
    hits = _search_hits(document)
    reranker = _RerankerStub(error=RagError("RERANK_UNAVAILABLE", "down"))
    data = _service(settings, hits, reranker).search(SearchRequest(query="蒜香", top_k=3))
    assert [item.recipe_id for item in data.items] == [hit.recipe_id for hit in hits]
    assert data.retrieval.degraded and not data.retrieval.reranked
    assert data.retrieval.threshold is None and data.retrieval.rejected is False
    assert reranker.calls == 1


def test_service_skips_rerank_when_recall_is_empty(tmp_path):
    settings = Settings(data_dir=tmp_path)
    reranker = _RerankerStub(scores=[])
    data = _service(settings, [], reranker).search(SearchRequest(query="库里没有这个"))
    assert data.items == [] and reranker.calls == 0
    assert data.retrieval.reranked is False and data.retrieval.rejected is False


def test_relevance_threshold_is_bounded_and_defaults_to_settings():
    with pytest.raises(ValidationError):
        SearchRequest(query="x", min_relevance=1.5)
    assert SearchRequest(query="x").min_relevance is None
    assert Settings().min_relevance == 0.20 and Settings().recall_k == 20


def test_reranker_rejects_misaligned_response(tmp_path):
    from recipe_rag.rerank import Reranker
    settings = Settings(data_dir=tmp_path, bailian_api_key=SecretStr("k"))

    def handler(request):
        return httpx.Response(200, json={"output": {"results": [{"index": 0, "relevance_score": 0.5}]}})

    reranker = Reranker(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        with pytest.raises(RagError, match="unordered"):
            reranker.score("蒜香", ["doc-a", "doc-b"])
        assert reranker.score("蒜香", []) == []
    finally:
        reranker.close()


def test_reranker_requires_key_and_reports_transport_failure(tmp_path):
    from recipe_rag.rerank import Reranker
    with pytest.raises(RagError, match="key"):
        Reranker(Settings(data_dir=tmp_path), client=httpx.Client()).score("q", ["doc"])

    def handler(request):
        raise httpx.ConnectTimeout("timed out")

    settings = Settings(data_dir=tmp_path, bailian_api_key=SecretStr("k"))
    reranker = Reranker(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        with pytest.raises(RagError) as failure:
            reranker.score("q", ["doc"])
        assert failure.value.code == "RERANK_UNAVAILABLE"
    finally:
        reranker.close()


@pytest.mark.parametrize("bad_score", [
    "NaN", "Infinity", "-Infinity", -0.01, 1.01, True, None, {}, "not-a-number",
])
def test_invalid_rerank_scores_degrade_to_original_vector_order(tmp_path, document, bad_score):
    from recipe_rag.rerank import Reranker

    settings = Settings(data_dir=tmp_path, bailian_api_key=SecretStr("k"))
    hits = _search_hits(document)
    rows = [
        {"index": 0, "relevance_score": 0.9},
        {"index": 1, "relevance_score": bad_score},
        {"index": 2, "relevance_score": 0.3},
    ]
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"output": {"results": rows}})
    ))
    reranker = Reranker(settings, client=client)
    try:
        with pytest.raises(RagError) as error:
            reranker.score("q", ["a", "b", "c"])
        assert error.value.code == "RERANK_RESPONSE_INVALID"
        data = _service(settings, hits, reranker).search(SearchRequest(query="q", top_k=3))
        assert [item.recipe_id for item in data.items] == [item.recipe_id for item in hits]
        assert data.retrieval.degraded and not data.retrieval.reranked
        assert data.retrieval.threshold is None and not data.retrieval.rejected
    finally:
        reranker.close()


@pytest.mark.parametrize("index", [True, 0.0, "0", None])
def test_reranker_rejects_non_integer_indices(tmp_path, index):
    from recipe_rag.rerank import Reranker

    settings = Settings(data_dir=tmp_path, bailian_api_key=SecretStr("k"))
    rows = [{"index": index, "relevance_score": 0.5}]
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"output": {"results": rows}})
    ))
    reranker = Reranker(settings, client=client)
    try:
        with pytest.raises(RagError) as error:
            reranker.score("q", ["a"])
        assert error.value.code == "RERANK_RESPONSE_INVALID"
    finally:
        reranker.close()


def test_reranker_accepts_bounds_and_preserves_input_order(tmp_path):
    from recipe_rag.rerank import Reranker

    settings = Settings(data_dir=tmp_path, bailian_api_key=SecretStr("k"))
    rows = [{"index": 1, "relevance_score": "1"}, {"index": 0, "relevance_score": 0}]
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"output": {"results": rows}})
    ))
    reranker = Reranker(settings, client=client)
    try:
        assert reranker.score("q", ["a", "b"]) == [0.0, 1.0]
    finally:
        reranker.close()
