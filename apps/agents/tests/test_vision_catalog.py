"""局部消费离线替身，不证明权威 DTO 或目录服务已经接通。"""

import copy
from types import SimpleNamespace

import pytest

from test_vision_quality import run_case, food
from fridge_agents.vision.catalog import lookup_foods
from fridge_agents.vision.catalog import CatalogLookup
from pydantic import ValidationError


def decode_stub(payload):
    # 正式调用层必须替换为权威 CatalogResult.model_validate。
    return SimpleNamespace(model_dump=lambda **kwargs: payload)


def payload(status="matched", count=1):
    return {"query": "西红柿", "normalized_name": "西红柿", "normalizer_version": "nfkc-casefold-space-1",
        "status": status, "candidates": [{"food_id": f"fixture-food-{i}", "food_version": 1,
        "name": "家庭别名目标", "category": {"category_id": "fixture-category", "name": "测试分类", "version": 1},
        "evidence": [{"kind": "household_alias", "record_id": "fixture-alias", "record_version": 1,
        "matched_text": "西红柿", "source_ref": "fixture-source", "source_version": "test-1"}]} for i in range(count)]}


@pytest.mark.parametrize("status,count", [("matched", 1), ("ambiguous", 2), ("unmatched", 0)])
def test_catalog_status_preserves_raw_name_and_observation(run_case, status, count):
    result, _, _ = run_case([food()])
    before = result.model_dump()
    def query(**kwargs):
        assert kwargs == {"name": "西红柿", "locale": "zh-CN"}
        return payload(status, count)
    entry = lookup_foods(result, query=query, decode=decode_stub)[0]
    assert (entry.lookup_status, entry.match_status) == ("succeeded", status)
    assert entry.catalog_result["candidates"] == payload(status, count)["candidates"]
    assert result.model_dump() == before
    assert result.foods[0].standard_name == "番茄"


def test_not_configured_and_unknown_do_not_query(run_case):
    result, _, _ = run_case([food()])
    assert lookup_foods(result)[0].lookup_status == "not_queried"
    result, _, _ = run_case([food(food_name="不确定", category="不确定", status="uncertain", count=None)])
    def forbidden(**kwargs):
        pytest.fail("未知食品不应被目录命中升级")
    assert lookup_foods(result, query=forbidden, decode=decode_stub)[0].match_status is None
    assert result.foods[0].status == "uncertain"


def test_query_failure_is_not_unmatched_or_secret_output(run_case):
    result, _, _ = run_case([food()])
    def failed(**kwargs):
        raise TimeoutError("secret-auth-detail")
    entry = lookup_foods(result, query=failed, decode=decode_stub)[0]
    assert (entry.lookup_status, entry.match_status) == ("failed", None)
    assert entry.catalog_result is None
    assert "secret-auth-detail" not in entry.model_dump_json()


@pytest.mark.parametrize("change", ["wrong_query", "wrong_status", "no_id", "duplicate", "decoder_error"])
def test_invalid_catalog_results_fail_closed(run_case, change):
    result, _, _ = run_case([food()])
    body = payload()
    if change == "wrong_query":
        body["query"] = "番茄"
    elif change == "wrong_status":
        body["status"] = "unmatched"
    elif change == "no_id":
        body["candidates"][0]["food_id"] = None
    elif change == "duplicate":
        body["status"] = "ambiguous"
        body["candidates"].append(copy.deepcopy(body["candidates"][0]))
    def decoder(raw):
        if change == "decoder_error":
            raise ValueError("private invalid payload")
        return decode_stub(raw)
    entry = lookup_foods(result, query=lambda **kwargs: body, decode=decoder)[0]
    assert (entry.lookup_status, entry.match_status) == ("failed", None)
    assert entry.catalog_result is None


def test_missing_decoder_blocks_query_and_empty_observation_has_no_lookup(run_case):
    result, _, _ = run_case([food()])
    def forbidden(**kwargs):
        pytest.fail("未配置权威解码器不得调用")
    assert lookup_foods(result, query=forbidden)[0].error_code == "CATALOG_DECODER_REQUIRED"
    result, _, _ = run_case([])
    assert lookup_foods(result, query=forbidden, decode=decode_stub) == []


@pytest.mark.parametrize("changes", [
    {"lookup_status": "succeeded"},
    {"lookup_status": "failed"},
    {"match_status": "unmatched"},
    {"catalog_result": payload()},
    {"food_index": True},
    {"query_name": " "},
    {"lookup_status": "succeeded", "match_status": "matched", "catalog_result": payload(), "error_code": "CATALOG_QUERY_FAILED"},
])
def test_catalog_handoff_rejects_contradictory_states(changes):
    values = {"food_index": 0, "query_name": "西红柿"}
    values.update(changes)
    with pytest.raises(ValidationError):
        CatalogLookup.model_validate(values)


def test_lookup_snapshots_are_independent_of_reused_decoder_buffers(run_case):
    result, _, _ = run_case([food()])
    buffer = payload()
    entry = lookup_foods(result, query=lambda **kwargs: buffer, decode=decode_stub)[0]
    buffer["candidates"][0]["evidence"][0]["source_version"] = "changed-after-return"
    assert entry.catalog_result["candidates"][0]["evidence"][0]["source_version"] == "test-1"
