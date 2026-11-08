"""验证文件边界与练习数据隔离；不会进行模型调用。"""

import json
from pathlib import Path

from fridge_agents.cli import main


def test_cli_rejects_output_over_input(workspace, monkeypatch):
    source = workspace.root / "input.json"
    original = '{"request_id":"x","food_name":"茄子"}'
    source.write_text(original, encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["fridge-agents", "--workspace", str(workspace.root),
                                    "analysis", "--input", str(source), "--output", str(source)])
    assert main() == 2
    assert source.read_text(encoding="utf-8") == original


def test_cli_refuses_fixture_without_flag(workspace, monkeypatch):
    source = workspace.root / "input.json"
    source.write_text('{"request_id":"x","food_name":"茄子"}', encoding="utf-8")
    catalog = workspace.root / "catalog.json"
    catalog.write_text('{"mode":"fixture"}', encoding="utf-8")
    output = workspace.root / "output.json"
    monkeypatch.setattr("sys.argv", ["fridge-agents", "--workspace", str(workspace.root),
                                    "analysis", "--input", str(source), "--catalog", str(catalog),
                                    "--output", str(output)])
    assert main() == 2
    assert not output.exists()


def test_cli_rejects_output_outside_workspace(workspace, monkeypatch):
    monkeypatch.setattr("sys.argv", ["fridge-agents", "--workspace", str(workspace.root),
                                    "analysis", "--input", "input.json", "--output", "../outside.json"])
    assert main() == 2


def test_default_usda_record_matches_preserved_source_fields():
    """防止以后手改默认目录时误改单位或数字；源自实际查询记录。"""
    from decimal import Decimal
    from fridge_agents.analysis.schemas import Catalog
    root = Path(__file__).resolve().parents[1] / "data"
    catalog = Catalog.model_validate_json((root / "catalog.json").read_text(encoding="utf-8"))
    provenance = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
    record = next(item for item in catalog.nutrition if item.record_id == "usda_fdc_169228")
    assert record.food_state == "raw"
    assert record.basis == "per_100g"
    assert catalog.mode == "reference"
    for field in provenance["fields"]:
        assert getattr(record.nutrients, field["field"]) == Decimal(field["amount"])
