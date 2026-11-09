"""RAG 命令和分析子图入口验证，模型以测试对象替代。"""

from argparse import Namespace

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
    import json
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
