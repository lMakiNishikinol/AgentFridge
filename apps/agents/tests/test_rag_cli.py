"""RAG 命令和分析子图入口验证，模型以测试对象替代。"""

from argparse import Namespace
import json

import httpx
import pytest

from fridge_agents.cli import main, run_analysis


def test_cli_cannot_overwrite_source_corpus(workspace, monkeypatch):
    path = workspace.root / "corpus.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["fridge-agents", "--workspace", str(workspace.root),
        "rag-index", "--corpus", str(path), "--output", str(path), "--overwrite"])
    assert main() == 2
    assert path.read_text(encoding="utf-8") == "{}"


def test_cli_cannot_overwrite_vector_index_when_querying(workspace, monkeypatch):
    path = workspace.root / "index.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["fridge-agents", "--workspace", str(workspace.root),
        "rag-query", "--input", "request.json", "--rag-index", str(path), "--output", str(path)])
    assert main() == 2
    assert path.read_text(encoding="utf-8") == "{}"


def test_rag_connection_failure_reports_code_without_traceback(workspace, monkeypatch, capsys):
    from fridge_agents.errors import AgentFailure
    def fail(*args):
        raise AgentFailure("AUTH_FAILED", "现有认证失效")
    monkeypatch.setattr("fridge_agents.cli.run_index", fail)
    monkeypatch.setattr("sys.argv", ["fridge-agents", "--workspace", str(workspace.root),
        "rag-index", "--output", "index.json"])
    assert main() == 1
    assert "AUTH_FAILED" in capsys.readouterr().out


def test_analysis_without_rag_never_initializes_models(workspace, analysis_input, fixture_catalog, monkeypatch):
    request, catalog = workspace.root / "request.json", workspace.root / "catalog.json"
    request.write_text(json.dumps(analysis_input), encoding="utf-8")
    catalog.write_text(fixture_catalog.model_dump_json(), encoding="utf-8")
    def forbidden(*args):
        pytest.fail("未启用 RAG 时不应初始化模型")
    monkeypatch.setattr("fridge_agents.cli.make_rag_service", forbidden)
    args = Namespace(input=request, catalog=catalog, allow_fixture=True, rag_index=None)
    result = run_analysis(args, workspace)
    assert result["result"]["rag"] is None
    assert "rag_usage" not in result


@pytest.mark.parametrize("hit_id, suggestion_status", [
    ("fixture_eggplant_raw", "ok"),
    ("outside_catalog", "unavailable"),
])
def test_nutrition_rag_requires_food_confirmation(
    workspace, analysis_input, fixture_catalog, monkeypatch, hit_id, suggestion_status,
):
    from fridge_agents.analysis import nutrition_rag

    catalog = fixture_catalog.model_copy(update={"mode": "reference"})
    request_path, catalog_path = workspace.root / "request.json", workspace.root / "catalog.json"
    catalog_path.write_text(catalog.model_dump_json(), encoding="utf-8")
    calls = []

    def search(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"record_id": hit_id, "score": 0.99}], "request_id": "test"})

    client = httpx.Client(transport=httpx.MockTransport(search))
    monkeypatch.setattr(nutrition_rag.httpx, "Client", lambda **kwargs: client)
    monkeypatch.setenv("RAG_API_TOKEN", "x" * 32)
    args = Namespace(input=request_path, catalog=catalog_path, allow_fixture=False, rag_index=None,
                     nutrition_rag_url="http://127.0.0.1:8092")
    request_path.write_text(json.dumps({**analysis_input, "food_name": "紫色长条蔬菜"}), encoding="utf-8")
    bundle = run_analysis(args, workspace)
    assert calls[0]["food_state"] == "raw"
    assert bundle["nutrition_suggestions"]["status"] == suggestion_status
    assert bundle["result"]["nutrition_per_100g"] is None
    assert bundle["result"]["nutrition_for_weight"] is None

    request_path.write_text(json.dumps({**analysis_input, "nutrition_record_id": "fixture_eggplant_raw"}),
                            encoding="utf-8")
    bundle = run_analysis(args, workspace)
    assert len(calls) == 1
    assert "nutrition_suggestions" not in bundle
    assert bundle["result"]["nutrition_record_id"] == "fixture_eggplant_raw"
    assert bundle["result"]["nutrition_for_weight"] is not None
