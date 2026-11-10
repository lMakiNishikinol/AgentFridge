"""Checkout DTO/example integration; synthetic images, no HTTP, SQL or live authority."""

import importlib.util
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from test_vision_quality import food, run_case

from fridge_agents.vision.catalog import lookup_foods
from fridge_agents.vision.schemas import VisionResult

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = json.loads((ROOT / "apps/backend/docs/catalog/responses.example.json").read_text(encoding="utf-8"))
SUCCESS = [case for case in EXAMPLES["examples"] if case["body"]["ok"]]


@pytest.fixture(scope="module")
def directory_decoder():
    # Only the module-local DTO is loaded. Product code does not import backend
    # modules; A must inject the published decoder and authenticated query later.
    path = ROOT / "apps/backend/app/catalog/schemas.py"
    name = "_catalog_schema_checkout_integration"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    try:
        yield module.CatalogResult.model_validate
    finally:
        sys.modules.pop(name, None)


@pytest.mark.parametrize("case", SUCCESS, ids=lambda case: case.get("case", case["body"]["data"]["status"]))
def test_actual_catalog_examples_decode_without_changing_vision(case, directory_decoder, run_case):
    name = case["request"]["name"]
    observed, _, _ = run_case([food(food_name=name)])
    before = observed.model_dump(mode="json")
    calls = []

    def query(**kwargs):
        calls.append(kwargs)
        # This synthetic callable represents the trusted layer AFTER envelope
        # checks, not an HTTP client or a successful authentication operation.
        return deepcopy(case["body"]["data"])

    entry = lookup_foods(observed, query=query, decode=directory_decoder)[0]
    assert calls == [{"name": name, "locale": "zh-CN"}]
    assert entry.lookup_status == "succeeded"
    assert entry.match_status == case["body"]["data"]["status"]
    assert entry.catalog_result == directory_decoder(case["body"]["data"]).model_dump(mode="json")
    assert observed.model_dump(mode="json") == before
    # A wire roundtrip must retain foods, not only the narrower R01 response.
    pair = json.loads(json.dumps({"observation": before, "catalog": entry.model_dump(mode="json")}))
    restored = VisionResult.model_validate(pair["observation"])
    assert restored.foods[0].raw_model_name == name
    assert restored.foods[0].normalization == observed.foods[0].normalization
    assert pair["catalog"]["food_index"] == 0
    assert pair["catalog"]["catalog_result"] == entry.catalog_result


def test_error_envelope_is_never_a_catalog_body(directory_decoder, run_case):
    observed, _, _ = run_case([food()])
    failure = next(case["body"] for case in EXAMPLES["examples"] if not case["body"]["ok"])
    entry = lookup_foods(observed, query=lambda **kw: deepcopy(failure), decode=directory_decoder)[0]
    assert entry.lookup_status == "failed"
    assert entry.match_status is None and entry.catalog_result is None
    assert entry.error_code == "INVALID_CATALOG_RESULT"


@pytest.mark.parametrize("change", ["unknown_normalizer", "bad_food_version", "missing_evidence", "wrong_query"])
def test_real_decoder_blocks_broken_catalog_metadata(change, directory_decoder, run_case):
    observed, _, _ = run_case([food()])
    body = deepcopy(next(case["body"]["data"] for case in SUCCESS
                         if case["request"]["name"] == "西红柿"))
    if change == "unknown_normalizer":
        body["normalizer_version"] = "unregistered-normalizer"
    elif change == "bad_food_version":
        body["candidates"][0]["food_version"] = True
    elif change == "missing_evidence":
        body["candidates"][0]["evidence"] = []
    else:
        body["query"] = "另一个食品"
    entry = lookup_foods(observed, query=lambda **kw: body, decode=directory_decoder)[0]
    assert entry.lookup_status == "failed" and entry.match_status is None
    assert entry.catalog_result is None


def test_actual_decoder_never_causes_uncertain_food_to_query(directory_decoder, run_case):
    observed, _, _ = run_case([food(food_name="不确定", category="不确定", status="uncertain", count=None)])

    def forbidden(**kwargs):
        pytest.fail("Directory evidence cannot upgrade an uncertain visual identity")

    entry = lookup_foods(observed, query=forbidden, decode=directory_decoder)[0]
    assert entry.lookup_status == "not_queried"
    assert observed.foods[0].standard_name is None
