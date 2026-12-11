"""Tavily 联网端口的离线验证：全部走 httpx.MockTransport，不联网。"""

import json
from datetime import UTC, datetime

import httpx
import pytest

from fridge_agents.deploy.tavily_web import TavilyWebClient
from fridge_agents.planning.meal_evidence import RecipeSnapshot
from fridge_agents.planning.web_recipes import WebExecutionContext
from fridge_bridge.contracts import digest

NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)
EXECUTION = WebExecutionContext(
    task_id="task-1",
    context_id="context-1",
    input_version=1,
    operation_id="op-1",
    execution_not_after="2099-01-01T00:00:00+00:00",
)


def make_client(handler, *, key="tvly-unit-test"):
    return TavilyWebClient(
        key,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )


def test_search_maps_hits_to_ok_and_truncates_to_five():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["auth"] = request.headers["authorization"]
        seen["query"] = json.loads(request.content)["query"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {"url": f"https://example.com/recipe-{index}", "title": f"菜谱{index}"}
                    for index in range(8)
                ]
            },
        )

    reply = make_client(handler).search("土豆 菜谱", EXECUTION)

    assert reply.status == "ok"
    assert len(reply.hits) == 5
    assert seen == {
        "path": "/search",
        "auth": "Bearer tvly-unit-test",
        "query": "土豆 菜谱",
    }


def test_search_maps_empty_results_to_no_hits():
    reply = make_client(lambda request: httpx.Response(200, json={"results": []})).search(
        "没有命中的查询", EXECUTION
    )
    assert reply.status == "no_hits" and reply.hits == []


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(503, text="upstream error"),
        lambda request: httpx.Response(200, text="not-json"),
        lambda request: (_ for _ in ()).throw(
            httpx.ReadTimeout("slow", request=request)
        ),
    ],
)
def test_search_never_reports_success_when_unavailable(handler):
    reply = make_client(handler).search("土豆", EXECUTION)
    assert reply.status == "unavailable" and reply.hits == []


def test_search_without_key_is_unavailable_and_does_not_call_network(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    called = []

    def handler(request):
        called.append(request)
        return httpx.Response(200, json={"results": []})

    client = TavilyWebClient(
        None,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )
    assert client.search("土豆", EXECUTION).status == "unavailable"
    with pytest.raises(ValueError, match="TAVILY_NOT_CONFIGURED"):
        client.extract("https://example.com/recipe", EXECUTION)
    assert called == []


def test_extract_returns_hash_bound_snapshot():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["urls"] = json.loads(request.content)["urls"]
        return httpx.Response(
            200,
            json={"results": [{"url": seen["urls"][0], "raw_content": "土豆切丝\n下锅翻炒"}]},
        )

    snapshot = make_client(handler).extract("https://example.com/recipe", EXECUTION)

    assert seen == {"path": "/extract", "urls": ["https://example.com/recipe"]}
    assert str(snapshot.url) == "https://example.com/recipe"
    assert snapshot.content == "土豆切丝\n下锅翻炒"
    assert snapshot.content_hash == digest(snapshot.content)
    assert snapshot.retrieved_at == NOW
    # 快照自校验：内容被改写就不通过。
    with pytest.raises(ValueError, match="SOURCE_HASH_INVALID"):
        RecipeSnapshot.model_validate(
            {**snapshot.model_dump(mode="json"), "content": "被改写的正文"}
        )


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(200, json={"results": []}),
        lambda request: httpx.Response(500, text="upstream error"),
        lambda request: (_ for _ in ()).throw(
            httpx.ConnectError("dns", request=request)
        ),
    ],
)
def test_extract_failures_raise_for_web_explorer_failure_receipts(handler):
    with pytest.raises(ValueError):
        make_client(handler).extract("https://example.com/recipe", EXECUTION)
