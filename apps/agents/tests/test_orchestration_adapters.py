"""真实 HTTP 客户端的固定传输样例及工具写入对账。"""

import json

import httpx
import pytest
from fridge_bridge.business import proposal_hash
from pydantic import SecretStr
from test_meal_orchestration import candidates as candidates
from test_meal_orchestration import context as context
from test_meal_orchestration import meal_input as meal_input
from test_orchestration import identity as identity
from test_orchestration import planner_request as planner_request
from test_proposal_orchestration import proposal as proposal

from fridge_agents.orchestration.transport.adapters import (
    RecipeSearchClient,
    StreamableMCPClient,
    ToolExecutor,
)


def test_rag_api_preserves_candidates_and_scope(meal_input, candidates):
    meal_input.conditions.setdefault("c_planning", {})["dishes"] = ["番茄炒蛋"]

    def transport(request):
        assert request.url.path == "/v1/recipes/search"
        assert request.headers["authorization"] == "Bearer test-token"
        assert json.loads(request.content)["query"] == "番茄炒蛋"
        return httpx.Response(200, json={"request_id": "rag-1", "data": candidates.model_dump(mode="json")})

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        adapter = RecipeSearchClient("https://rag.example", SecretStr("test-token"), client=client)
        result = adapter.search(meal_input, "fixture-query")
    assert result.scope == meal_input.scope
    assert result.data == candidates


@pytest.mark.parametrize("sse", [False, True])
def test_mcp_initializes_and_accepts_json_and_sse(tmp_path, context, sse):
    calls = []

    def transport(request):
        body = json.loads(request.content)
        calls.append(body["method"])
        if body["method"] == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "session-1"},
                json={
                    "jsonrpc": "2.0",
                    "id": "initialize",
                    "result": {"protocolVersion": "2025-11-25"},
                },
            )
        assert request.headers["mcp-session-id"] == "session-1"
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        args = body["params"]["arguments"]
        assert args["business"] == {}
        result = {
            "ok": True,
            "request_id": "request-1",
            "data": context.model_dump(mode="json"),
            "error": None,
        }
        response = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {
                "structuredContent": result,
                "content": [{"type": "text", "text": json.dumps(result)}],
            },
        }
        if sse:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=f"event: message\ndata: {json.dumps(response)}\n\n",
            )
        return httpx.Response(200, json=response)

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        mcp = StreamableMCPClient(
            "https://relay.example/mcp", SecretStr("test-token"), protocol_version="2025-11-25", client=client
        )
        executor = ToolExecutor(tmp_path, "request-1", "context-1", mcp)
        assert executor.execute("fridge_context", {}, logical_id="read").ok
        assert executor.execute("fridge_context", {}, logical_id="read").ok
    assert calls == ["initialize", "notifications/initialized", "tools/call"]


def test_unknown_write_is_reconciled_using_original_ids(tmp_path, proposal):
    sent = []
    stored = {}

    def transport(name, call):
        sent.append(call)
        stored.update(
            {
                "ok": True,
                "request_id": "request-1",
                "error": None,
                "data": {
                    "result_ref": "draft-1",
                    "proposal_version": 1,
                    "payload_hash": proposal_hash(proposal),
                    "state": "draft",
                },
            }
        )
        raise httpx.ReadTimeout("response lost")

    first = ToolExecutor(tmp_path, "request-1", "context-1", transport)
    assert (
        first.execute(
            "fridge_proposal_create", proposal.model_dump(mode="json"), logical_id="save"
        ).error.code
        == "OUTCOME_UNKNOWN"
    )
    assert (
        first.execute(
            "fridge_proposal_create", proposal.model_dump(mode="json"), logical_id="save"
        ).error.code
        == "OUTCOME_UNKNOWN"
    )
    assert len(sent) == 1

    def reconcile(name, call):
        assert call.execution_id == sent[0].execution_id
        assert call.operation_id == sent[0].operation_id
        return stored

    recovered = ToolExecutor(tmp_path, "request-1", "context-1", transport, reconcile=reconcile)
    result = recovered.execute("fridge_proposal_create", proposal.model_dump(mode="json"), logical_id="save")
    assert result.ok
    assert (
        recovered.execute("fridge_proposal_create", proposal.model_dump(mode="json"), logical_id="save")
        == result
    )
    assert len(sent) == 1


def test_tool_logical_id_cannot_change_content(tmp_path, proposal):
    executor = ToolExecutor(
        tmp_path, "request-1", "context-1", lambda *args: (_ for _ in ()).throw(httpx.ReadTimeout("lost"))
    )
    executor.execute("fridge_proposal_create", proposal.model_dump(mode="json"), logical_id="save")
    changed = proposal.model_dump(mode="json")
    changed["payload"]["options"][0]["title"] = "修改菜谱"
    with pytest.raises(ValueError, match="EXECUTION_CONFLICT"):
        executor.execute("fridge_proposal_create", changed, logical_id="save")


def test_confirmed_not_started_retries_using_same_operation(tmp_path, proposal):
    sent = []

    def lost(name, call):
        sent.append(call)
        raise httpx.ReadTimeout("lost")

    business = proposal.model_dump(mode="json")
    ToolExecutor(tmp_path, "request-1", "context-1", lost).execute(
        "fridge_proposal_create", business, logical_id="save"
    )

    def reconcile(name, call):
        assert call == sent[0]
        return {
            "ok": False,
            "request_id": "request-1",
            "data": None,
            "error": {"code": "NOT_STARTED", "message": "已确认尚未执行"},
        }

    def success(name, call):
        assert call == sent[0]
        sent.append(call)
        return {
            "ok": True,
            "request_id": "request-1",
            "error": None,
            "data": {
                "result_ref": "draft-1",
                "proposal_version": 1,
                "payload_hash": proposal_hash(proposal),
                "state": "draft",
            },
        }

    executor = ToolExecutor(tmp_path, "request-1", "context-1", success, reconcile=reconcile)
    assert (
        executor.execute(
            "fridge_proposal_create", business, logical_id="save", reconcile_only=True
        ).error.code
        == "NOT_STARTED"
    )
    assert len(sent) == 1
    assert executor.execute("fridge_proposal_create", business, logical_id="save").ok
    assert len(sent) == 2 and sent[0] == sent[1]


def test_reconcile_only_does_not_register_or_send_a_new_operation(tmp_path, proposal):
    def unexpected(*args):
        pytest.fail("没有已登记操作时不能发起工具调用")

    executor = ToolExecutor(tmp_path, "request-1", "context-1", unexpected, reconcile=unexpected)
    result = executor.execute(
        "fridge_proposal_create", proposal.model_dump(mode="json"), logical_id="save", reconcile_only=True
    )
    assert result.error.code == "OUTCOME_UNKNOWN"
    assert list(tmp_path.iterdir()) == []
