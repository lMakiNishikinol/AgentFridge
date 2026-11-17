"""Offline name-candidate audit derived from PR #35; never creates identity mappings."""

import argparse
import csv
import hashlib
import io
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

# Support direct invocation without installing or modifying a shared environment.
sys.dont_write_bytecode = True
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.catalog.schemas import NORMALIZER_VERSION, normalize_name  # noqa: E402 - bootstrap path first
from app.catalog.seed import SeedDraft  # noqa: E402 - bootstrap path first

AUDIT_VERSION = "catalog-nutrition-identity-audit-v1"
WORKSPACE = Path(__file__).resolve().parents[3]


def _workspace_paths(paths):
    root = WORKSPACE.resolve(strict=True)
    resolved = [path.resolve() for path in paths]
    if any(not path.is_relative_to(root) for path in resolved):
        raise ValueError("All paths must stay inside the project workspace")
    return resolved


def _runtime_dirs():
    temporary, cache = _workspace_paths([WORKSPACE / ".tmp/audit", WORKSPACE / ".tmp/audit-cache"])
    for path in (temporary, cache):
        path.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        TEMP=str(temporary),
        TMP=str(temporary),
        TMPDIR=str(temporary),
        XDG_CACHE_HOME=str(cache),
        RUFF_CACHE_DIR=str(cache / "ruff"),
        PYTHONPYCACHEPREFIX=str(cache / "python"),
        PYTHONDONTWRITEBYTECODE="1",
    )
    tempfile.tempdir = str(temporary)
    sys.dont_write_bytecode = True


STATUSES = ("unique_name_candidate", "ambiguous", "uncovered")
CSV_FIELDS = ("record_id", "food_name", "food_state", "source_url", "source_version")


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def _nutrition(data):
    if not isinstance(data, dict) or not isinstance(data.get("nutrition"), list):
        raise ValueError("nutrition JSON must contain a nutrition list")
    records = data["nutrition"]
    for index, item in enumerate(records, 1):
        if not isinstance(item, dict):
            raise ValueError(f"nutrition row {index} must be an object")
        for field in ("record_id", "food_name"):
            _text(item.get(field), f"nutrition row {index}.{field}")
        if item.get("food_state") not in ("raw", "cooked", "packaged"):
            raise ValueError(f"nutrition row {index} has invalid food_state")
        aliases = item.get("aliases", [])
        if not isinstance(aliases, list):
            raise ValueError(f"nutrition row {index}.aliases must be a list")
        for name in [item["food_name"], *aliases]:
            normalize_name(_text(name, f"nutrition row {index} name"))
        if not isinstance(item.get("source"), dict):
            raise ValueError(f"nutrition row {index}.source must be an object")
        for field in ("source_id", "title", "url", "version"):
            _text(item["source"].get(field), f"nutrition row {index}.source.{field}")
    return records


def _group_ids(rows):
    grouped = defaultdict(list)
    for number, row in enumerate(rows, 1):
        grouped[row["record_id"]].append((number, row))
    return grouped


def _consistency(records, csv_bytes):
    reader = csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"), newline=""), strict=True)
    headers = reader.fieldnames or []
    if len(headers) != len(set(headers)):
        raise ValueError("CSV contains duplicate column names")
    rows = list(reader)
    if any(None in row or any(v is None for v in row.values()) for row in rows):
        raise ValueError("CSV row width does not match its header")
    differences = []
    missing_columns = sorted(set(CSV_FIELDS) - set(headers))
    if missing_columns:
        differences.append({"kind": "missing_csv_columns", "columns": missing_columns})
    if "record_id" not in headers:
        return {"ok": False, "csv_row_count": len(rows), "differences": differences}
    if any(not row["record_id"].strip() for row in rows):
        raise ValueError("CSV contains an empty record_id")
    left, right = _group_ids(records), _group_ids(rows)
    for side, grouped in (("json", left), ("csv", right)):
        for record_id, entries in sorted(grouped.items()):
            if len(entries) > 1:
                differences.append(
                    {
                        "kind": f"duplicate_{side}_id",
                        "record_id": record_id,
                        "data_rows": [number for number, _ in entries],
                    }
                )
    for kind, ids in (
        ("missing_in_csv", left.keys() - right.keys()),
        ("extra_in_csv", right.keys() - left.keys()),
    ):
        for record_id in sorted(ids):
            differences.append({"kind": kind, "record_id": record_id})
    for record_id in sorted(left.keys() & right.keys()):
        # Do not arbitrarily pick a duplicate's first/last row for comparison.
        if len(left[record_id]) != 1 or len(right[record_id]) != 1:
            continue
        item, row = left[record_id][0][1], right[record_id][0][1]
        expected = {
            "food_name": item["food_name"],
            "food_state": item["food_state"],
            "source_url": item["source"]["url"],
            "source_version": item["source"]["version"],
        }
        for field, value in expected.items():
            if field in headers and value != row[field]:
                differences.append(
                    {
                        "kind": "field_mismatch",
                        "record_id": record_id,
                        "field": field,
                        "json_value": value,
                        "csv_value": row[field],
                    }
                )
    return {"ok": not differences, "csv_row_count": len(rows), "differences": differences}


def _status(count):
    return "uncovered" if count == 0 else "unique_name_candidate" if count == 1 else "ambiguous"


def audit(nutrition_path: Path, sources_path: Path, seed_path: Path) -> dict:
    nutrition_path, sources_path, seed_path = _workspace_paths(
        [nutrition_path, sources_path, seed_path]
    )
    _runtime_dirs()
    inputs = {}
    contents = {}
    for kind, path in (
        ("nutrition_json", nutrition_path),
        ("sources_csv", sources_path),
        ("directory_seed", seed_path),
    ):
        raw = path.read_bytes()
        contents[kind] = raw
        inputs[kind] = {
            "path": str(path.resolve()),
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    records = _nutrition(json.loads(contents["nutrition_json"].decode("utf-8-sig")))
    seed = SeedDraft.model_validate_json(contents["directory_seed"])
    consistency = _consistency(records, contents["sources_csv"])
    index = defaultdict(list)
    foods = {food.food_id: food for food in seed.foods}
    for food in seed.foods:
        index[normalize_name(food.name)].append(
            (food.food_id, "canonical", food.food_id, food.version, food.name)
        )
    for alias in seed.aliases:
        index[normalize_name(alias.name)].append(
            (alias.food_id, "global_alias", alias.alias_id, alias.version, alias.name)
        )
    statistics = {
        mode: dict.fromkeys(STATUSES, 0)
        for mode in ("primary_name", "primary_and_declared_aliases")
    }
    rows = []
    name_keys, state_keys = defaultdict(set), defaultdict(set)
    for number, record in enumerate(records, 1):
        candidates, primary_ids = {}, set()
        names = [
            ("food_name", record["food_name"]),
            *[("alias", name) for name in record.get("aliases", [])],
        ]
        for name_kind, name in names:
            normalized = normalize_name(name)
            name_keys[normalized].add(record["record_id"])
            state_keys[(normalized, record["food_state"])].add(record["record_id"])
            for food_id, kind, record_id, version, text in index.get(normalized, []):
                if name_kind == "food_name":
                    primary_ids.add(food_id)
                food = foods[food_id]
                entry = candidates.setdefault(
                    food_id,
                    {
                        "candidate_food_id": food_id,
                        "food_version": food.version,
                        "canonical_name": food.name,
                        "category_id": food.category_id,
                        "identity_confirmed": False,
                        "evidence": [],
                    },
                )
                evidence = {
                    "nutrition_name_kind": name_kind,
                    "nutrition_name": name,
                    "normalized_name": normalized,
                    "directory_name_kind": kind,
                    "directory_record_id": record_id,
                    "directory_record_version": version,
                    "directory_name": text,
                    "source_ref": seed.source_ref,
                    "source_version": seed.source_version,
                }
                if evidence not in entry["evidence"]:
                    entry["evidence"].append(evidence)
        primary_status, status = _status(len(primary_ids)), _status(len(candidates))
        statistics["primary_name"][primary_status] += 1
        statistics["primary_and_declared_aliases"][status] += 1
        rows.append(
            {
                "data_row": number,
                "nutrition_record": {
                    "record_id": record["record_id"],
                    "food_name": record["food_name"],
                    "aliases": record.get("aliases", []),
                    "food_state": record["food_state"],
                    "source": record["source"],
                },
                "primary_name_status": primary_status,
                "name_match_status": status,
                "nutrition_applicability": "not_assessed",
                "food_candidates": [candidates[key] for key in sorted(candidates)],
            }
        )
    collisions = [
        {"normalized_name": name, "nutrition_record_ids": sorted(ids)}
        for name, ids in sorted(name_keys.items())
        if len(ids) > 1
    ]
    state_collisions = [
        {"normalized_name": key[0], "food_state": key[1], "nutrition_record_ids": sorted(ids)}
        for key, ids in sorted(state_keys.items())
        if len(ids) > 1
    ]
    return {
        "audit_version": AUDIT_VERSION,
        "normalizer_version": NORMALIZER_VERSION,
        "inputs": inputs,
        "policy": {
            "unit": "nutrition_json_data_row",
            "duplicate_ids_are_errors": True,
            "matching": "normalized_full_string_equality",
            "locale": seed.locale,
            "directory_scope": "provided_global_demo_seed_only",
            "union_sources": ["canonical", "global_alias"],
            "no_identity_confirmation": True,
            "nutrition_applicability": "not_assessed",
        },
        "seed": {
            "example_only": seed.example_only,
            "source_ref": seed.source_ref,
            "source_version": seed.source_version,
            "food_count": len(seed.foods),
            "alias_count": len(seed.aliases),
        },
        "consistency": consistency,
        "summary": {
            "nutrition_rows": len(records),
            "unique_nutrition_record_ids": len({r["record_id"] for r in records}),
            "food_states": dict(sorted(Counter(r["food_state"] for r in records).items())),
            "statistics": statistics,
            "name_coverage_rows": {
                mode: counts["unique_name_candidate"] + counts["ambiguous"]
                for mode, counts in statistics.items()
            },
        },
        "nutrition_name_collisions": collisions,
        "nutrition_name_state_collisions": state_collisions,
        "records": rows,
    }


def _md(value):
    # Keep untrusted names/IDs from breaking tables or injecting Markdown markup.
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("|", "&#124;")
        .replace("`", "&#96;")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def markdown(report):
    lines = [
        "# 食品目录与营养资料只读审计",
        "",
        "仅名称候选，不是正式 food_id 映射；营养适用性未审核。演示 ID 不升级。",
        "",
        f"口径：{report['audit_version']}；规范化：{report['normalizer_version']}。",
        "",
        "| 输入 | 路径 | SHA-256 | 字节数 |",
        "| --- | --- | --- | ---: |",
    ]
    for kind, item in report["inputs"].items():
        lines.append(f"| {kind} | {_md(item['path'])} | {item['sha256']} | {item['bytes']} |")
    lines.extend(
        [
            "",
            "| 口径 | 覆盖行数 | 唯一名称候选 | 跨 food_id 歧义 | 未覆盖 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for mode, values in report["summary"]["statistics"].items():
        lines.append(
            f"| {mode} | {report['summary']['name_coverage_rows'][mode]} | "
            f"{values[STATUSES[0]]} | {values[STATUSES[1]]} | {values[STATUSES[2]]} |"
        )
    lines.extend(
        [
            "",
            f"food_state：{_md(report['summary']['food_states'])}。",
            "",
            "## JSON/CSV 一致性差异",
            "",
        ]
    )
    differences = report["consistency"]["differences"]
    lines.extend([f"- {_md(item)}" for item in differences] or ["无差异。"])
    lines.extend(["", "## 营养名称跨记录冲突", ""])
    lines.extend(
        [f"- {_md(item)}" for item in report["nutrition_name_collisions"]]
        or ["无忽略状态的名称冲突。"]
    )
    lines.extend(
        [
            "",
            "## 名称候选样例（每种状态最多 3 条）",
            "",
            "| record_id | 名称 | food_state | 候选演示 ID | 来源及版本 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for status in STATUSES:
        entries = [row for row in report["records"] if row["name_match_status"] == status][:3]
        for row in entries:
            record = row["nutrition_record"]
            values = [
                record["record_id"],
                record["food_name"],
                record["food_state"],
                [c["candidate_food_id"] for c in row["food_candidates"]],
                record["source"],
            ]
            lines.append("| " + " | ".join(_md(value) for value in values) + " |")
    lines.extend(
        [
            "",
            "完整记录、命中依据、输入路径及差异见配套 JSON。",
            "不查数据库或家庭别名，不选营养记录，不自动补别名，不确认食品身份。",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("nutrition-json", "sources-csv", "seed", "output-json", "output-md"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args(argv)
    inputs = [args.nutrition_json, args.sources_csv, args.seed]
    outputs = [args.output_json, args.output_md]
    try:
        paths = _workspace_paths(inputs + outputs)
        inputs, outputs = paths[:3], paths[3:]
        if len(set(paths)) != len(paths):
            raise ValueError("Input/output paths must be distinct")
        for output in outputs:
            for other in inputs + [p for p in outputs if p != output]:
                if output.exists() and other.exists() and output.samefile(other):
                    raise ValueError("Output must not alias an input or another output")
        _runtime_dirs()
        report = audit(*inputs)
        json_text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        md_text = markdown(report)
        for output, text in zip(outputs, (json_text, md_text), strict=True):
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(text, encoding="utf-8")
    except (OSError, ValueError, TypeError, csv.Error) as exc:
        print(f"Audit failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report["summary"], ensure_ascii=True))
    return 0 if report["consistency"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
