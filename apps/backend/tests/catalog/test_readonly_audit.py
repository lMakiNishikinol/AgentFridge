import csv
import hashlib
import io
import json
import os
import socket
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path

import pytest

from scripts import audit_catalog_nutrition as tool
from scripts.audit_catalog_nutrition import AUDIT_VERSION, audit, main, markdown

ROOT = Path(__file__).resolve().parents[4]
SEED = ROOT / "apps/backend/docs/catalog/seed.draft.json"


@pytest.mark.parametrize("position", [1, 3, 5, 7, 9])
def test_external_path_rejected_before_any_input_read(tmp_path, monkeypatch, position):
    paths = write_inputs(tmp_path)
    argv = args(paths, tmp_path)
    argv[position] = str(tmp_path.parent / "outside-project-file")
    monkeypatch.setattr(tool, "WORKSPACE", tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError("must reject before reading files")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    assert main(argv) == 2
    assert not (tmp_path / "out.json").exists()
    assert not (tmp_path / "out.md").exists()
    assert not (tmp_path / ".tmp").exists()


def test_dotdot_escape_rejected(tmp_path, monkeypatch):
    paths = write_inputs(tmp_path)
    monkeypatch.setattr(tool, "WORKSPACE", tmp_path)
    argv = args(paths, tmp_path)
    argv[9] = str(tmp_path / ".." / "escaped-report.md")
    assert main(argv) == 2
    assert not (tmp_path / "out.json").exists()


def test_symlink_escape_rejected(tmp_path, monkeypatch):
    paths = write_inputs(tmp_path)
    root = tmp_path / "workspace"
    root.mkdir()
    link = root / "escape"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(tmp_path)],
            check=True,
            capture_output=True,
        )
    monkeypatch.setattr(tool, "WORKSPACE", root)
    with pytest.raises(ValueError, match="workspace"):
        audit(link / paths[0].name, link / paths[1].name, link / paths[2].name)
    assert not (root / ".tmp").exists()


def test_runtime_directories_stay_inside_workspace(tmp_path, monkeypatch):
    paths = write_inputs(tmp_path)
    monkeypatch.setattr(tool, "WORKSPACE", tmp_path)
    assert main(args(paths, tmp_path)) == 0
    for key in ("TEMP", "TMP", "TMPDIR", "XDG_CACHE_HOME", "RUFF_CACHE_DIR", "PYTHONPYCACHEPREFIX"):
        assert Path(os.environ[key]).resolve().is_relative_to(tmp_path)
    assert Path(tempfile.tempdir).is_relative_to(tmp_path)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("Read-only audit must not connect to any service")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "create_connection", denied)


def record(record_id="nutrition_1", name="番茄", state="raw", aliases=None):
    return {
        "record_id": record_id,
        "food_name": name,
        "food_state": state,
        "aliases": aliases or [],
        "source": {
            "source_id": "independent_source_id",
            "title": "synthetic source",
            "url": "https://example.test/source",
            "version": "v1",
        },
    }


def csv_row(item):
    return {
        "record_id": item["record_id"],
        "food_name": item["food_name"],
        "food_state": item["food_state"],
        "source_url": item["source"]["url"],
        "source_version": item["source"]["version"],
    }


def write_inputs(tmp_path, records=None, csv_rows=None, seed=None):
    records = records if records is not None else [record()]
    rows = csv_rows if csv_rows is not None else [csv_row(r) for r in records]
    paths = [tmp_path / name for name in ("nutrition.json", "sources.csv", "seed.json")]
    paths[0].write_text(json.dumps({"nutrition": records}, ensure_ascii=False), encoding="utf-8")
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(csv_row(record())))
    writer.writeheader()
    writer.writerows(rows)
    paths[1].write_bytes(b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8"))
    paths[2].write_text(
        json.dumps(seed or json.loads(SEED.read_text(encoding="utf-8"))), encoding="utf-8"
    )
    return paths


def args(paths, tmp_path):
    return [
        "--nutrition-json",
        str(paths[0]),
        "--sources-csv",
        str(paths[1]),
        "--seed",
        str(paths[2]),
        "--output-json",
        str(tmp_path / "out.json"),
        "--output-md",
        str(tmp_path / "out.md"),
    ]


def test_same_food_merges_all_evidence_and_never_confirms_identity(tmp_path):
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    seed["aliases"].append(
        {"alias_id": "alias_canonical_text", "name": "番茄", "food_id": "food_tomato", "version": 2}
    )
    item = record(aliases=["西红柿", "番茄", "番茄"])
    paths = write_inputs(tmp_path, [item], seed=seed)
    result = audit(*paths)
    row = result["records"][0]
    assert row["nutrition_record"] == item
    assert row["nutrition_applicability"] == "not_assessed"
    assert row["name_match_status"] == "unique_name_candidate"
    assert len(row["food_candidates"]) == 1
    candidate = row["food_candidates"][0]
    assert candidate["identity_confirmed"] is False
    assert candidate["candidate_food_id"] == "food_tomato"
    assert len(candidate["evidence"]) == 5
    assert {e["directory_record_version"] for e in candidate["evidence"]} == {1, 2}
    assert all(e["directory_record_id"] != item["record_id"] for e in candidate["evidence"])


def test_distinct_foods_remain_ambiguous_even_across_nutrition_aliases(tmp_path):
    paths = write_inputs(tmp_path, [record(name="未知原名", aliases=["番茄", "青菜"])])
    row = audit(*paths)["records"][0]
    assert row["primary_name_status"] == "uncovered"
    assert row["name_match_status"] == "ambiguous"
    assert len(row["food_candidates"]) == 3


def test_state_and_preparation_are_preserved_without_fuzzy_mapping(tmp_path):
    items = [
        record("raw", "番茄"),
        record("cooked", "水煮番茄", "cooked"),
        record("product", "番茄酱", "packaged"),
    ]
    result = audit(*write_inputs(tmp_path, items))
    assert [r["name_match_status"] for r in result["records"]] == [
        "unique_name_candidate",
        "uncovered",
        "uncovered",
    ]
    assert [r["nutrition_record"]["food_state"] for r in result["records"]] == [
        "raw",
        "cooked",
        "packaged",
    ]


def test_normalization_uses_catalog_rule_and_captures_primary_vs_alias_counts(tmp_path):
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    seed["foods"][0]["name"] = "ABC Milk"
    paths = write_inputs(
        tmp_path,
        [record(name=" ＡＢＣ  Milk "), record("alias_only", "原名", aliases=["西红柿"])],
        seed=seed,
    )
    stats = audit(*paths)["summary"]["statistics"]
    assert stats["primary_name"] == {"unique_name_candidate": 1, "ambiguous": 0, "uncovered": 1}
    assert stats["primary_and_declared_aliases"]["unique_name_candidate"] == 2


@pytest.mark.parametrize("field", ["food_name", "food_state", "source_url", "source_version"])
def test_reports_exact_key_field_differences(tmp_path, field):
    item = record()
    csv_item = csv_row(item)
    csv_item[field] = "different"
    result = audit(*write_inputs(tmp_path, [item], [csv_item]))
    assert result["consistency"]["differences"] == [
        {
            "kind": "field_mismatch",
            "record_id": item["record_id"],
            "field": field,
            "json_value": csv_row(item)[field],
            "csv_value": "different",
        }
    ]


def test_missing_extra_and_duplicate_ids_are_not_silently_collapsed(tmp_path):
    items = [record(), record(), record("only_json")]
    rows = [csv_row(record()), csv_row(record()), csv_row(record("only_csv"))]
    result = audit(*write_inputs(tmp_path, items, rows))
    differences = result["consistency"]["differences"]
    assert {d["kind"] for d in differences} == {
        "duplicate_json_id",
        "duplicate_csv_id",
        "missing_in_csv",
        "extra_in_csv",
    }
    assert [d["data_rows"] for d in differences if "data_rows" in d] == [[1, 2], [1, 2]]
    assert result["summary"]["nutrition_rows"] == 3
    assert len(result["records"]) == 3


def test_name_collision_is_separate_from_food_id_ambiguity(tmp_path):
    items = [
        record("raw", "生板栗", aliases=["板栗"]),
        record("cooked", "熟板栗", "cooked", ["板栗"]),
    ]
    result = audit(*write_inputs(tmp_path, items))
    assert len(result["nutrition_name_collisions"]) == 1
    assert result["nutrition_name_state_collisions"] == []
    assert result["summary"]["statistics"]["primary_and_declared_aliases"]["uncovered"] == 2


def test_hashes_determinism_and_no_input_mutation(tmp_path):
    paths = write_inputs(tmp_path)
    before = [p.read_bytes() for p in paths]
    result = audit(*paths)
    assert result == audit(*paths)
    assert result["audit_version"] == AUDIT_VERSION
    assert [p.read_bytes() for p in paths] == before
    for info, raw in zip(result["inputs"].values(), before, strict=True):
        assert info["sha256"] == hashlib.sha256(raw).hexdigest()
        assert info["bytes"] == len(raw)
    paths[0].write_bytes(before[0] + b"\n")
    assert (
        audit(*paths)["inputs"]["nutrition_json"]["sha256"]
        != result["inputs"]["nutrition_json"]["sha256"]
    )


@pytest.mark.parametrize("exit_code", [0, 1])
def test_cli_writes_both_reports_and_signals_consistency(tmp_path, exit_code):
    item = record()
    row = csv_row(item)
    if exit_code:
        row["source_version"] = "different"
    paths = write_inputs(tmp_path, [item], [row])
    assert main(args(paths, tmp_path)) == exit_code
    result = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert result["consistency"]["ok"] is (exit_code == 0)
    assert "不是正式 food_id 映射" in (tmp_path / "out.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("bad_input", ["nutrition", "csv_header", "seed", "output_alias"])
def test_malformed_or_destructive_paths_fail_without_writing_reports(tmp_path, bad_input):
    paths = write_inputs(tmp_path)
    argv = args(paths, tmp_path)
    if bad_input == "nutrition":
        paths[0].write_text("{}", encoding="utf-8")
    elif bad_input == "csv_header":
        paths[1].write_text("record_id,record_id\nx,x\n", encoding="utf-8")
    elif bad_input == "seed":
        paths[2].write_text("{}", encoding="utf-8")
    else:
        argv[7] = str(paths[0])
    before = [p.read_bytes() for p in paths]
    assert main(argv) == 2
    assert [p.read_bytes() for p in paths] == before
    assert not (tmp_path / "out.json").exists()
    assert not (tmp_path / "out.md").exists()


def test_markdown_preserves_all_differences_and_escapes_table_content(tmp_path):
    item = record(name="a|b\n<c>")
    result = audit(*write_inputs(tmp_path, [item], [csv_row(record())]))
    saved = deepcopy(result)
    text = markdown(result)
    assert "field_mismatch" in text and "&#124;" in text and "&lt;c&gt;" in text
    assert result == saved


def test_main_data_reproduces_pr35_without_network(tmp_path):
    result = audit(
        ROOT / "apps/agents/data/nutrition/fridge-common.catalog.json",
        ROOT / "apps/agents/data/nutrition/fridge-common.sources.csv",
        SEED,
    )
    assert result["summary"]["nutrition_rows"] == 278
    assert result["consistency"]["ok"] is True
    assert result["summary"]["food_states"] == {"raw": 195, "cooked": 45, "packaged": 38}
    for stats in result["summary"]["statistics"].values():
        assert stats == {"unique_name_candidate": 2, "ambiguous": 0, "uncovered": 276}
    assert len(result["nutrition_name_collisions"]) == 2
    assert result["nutrition_name_state_collisions"] == []
    assert result["summary"]["name_coverage_rows"] == {
        "primary_name": 2,
        "primary_and_declared_aliases": 2,
    }


def test_output_hardlink_to_input_is_rejected(tmp_path):
    paths = write_inputs(tmp_path)
    target = tmp_path / "out.json"
    target.hardlink_to(paths[0])
    before = paths[0].read_bytes()
    assert main(args(paths, tmp_path)) == 2
    assert paths[0].read_bytes() == target.read_bytes() == before
    assert not (tmp_path / "out.md").exists()


def test_missing_csv_columns_are_reported_as_data_differences(tmp_path):
    paths = write_inputs(tmp_path)
    paths[1].write_text("record_id,food_name\nnutrition_1,番茄\n", encoding="utf-8")
    assert main(args(paths, tmp_path)) == 1
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["consistency"]["differences"] == [
        {
            "kind": "missing_csv_columns",
            "columns": ["food_state", "source_url", "source_version"],
        }
    ]


@pytest.mark.parametrize("mutation", ["state", "aliases", "source", "row_width", "md_alias"])
def test_invalid_structure_never_reaches_output_writes(tmp_path, mutation):
    paths = write_inputs(tmp_path)
    argv = args(paths, tmp_path)
    if mutation in {"state", "aliases", "source"}:
        data = json.loads(paths[0].read_text(encoding="utf-8"))
        key = {"state": "food_state", "aliases": "aliases", "source": "source"}[mutation]
        data["nutrition"][0][key] = "unsupported"
        paths[0].write_text(json.dumps(data), encoding="utf-8")
    elif mutation == "row_width":
        paths[1].write_text("record_id,food_name\nx,y,z\n", encoding="utf-8")
    else:
        argv[9] = argv[7]
    assert main(argv) == 2
    assert not (tmp_path / "out.json").exists()
    assert not (tmp_path / "out.md").exists()
