"""剩菜识别映射与保存历史判断：不联网，不将 fixture 当真实识图结果。"""

import hashlib
import json
from datetime import UTC, datetime

import pytest
from PIL import Image

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.leftovers import assess_leftovers
from fridge_agents.analysis.schemas import AnalysisInput, Catalog
from fridge_agents.analysis.tools import build_catalog_tools
from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.providers import ProviderReply


@pytest.fixture
def request_data():
    return {
        "request_id": "leftover-test", "food_name": "番茄炒蛋", "food_state": "cooked",
        "confirmed_leftover": True, "storage": "fridge", "temperature_c": "4",
        "as_of": "2026-11-08T19:00:00+08:00",
        "leftover_history": {"cooked_at": "2026-11-08T18:00:00+08:00", "room_minutes": 30,
            "ambient_max_c": "25", "history_complete": True, "cold_chain_confirmed": True,
            "fully_cooked_confirmed": True, "spoilage_reported": False,
            "ordinary_cooked_dish_confirmed": True,
            "handling_pattern": "fresh_or_refrigerated"},
    }


def assess(data):
    return assess_leftovers(AnalysisInput.model_validate(data))


def test_recent_dish_has_conditional_window(request_data):
    result = assess(request_data)
    assert result.decision == "conditional_storage"
    assert result.recommended_use_by_max.isoformat() == "2026-11-12T18:00:00+08:00"
    assert result.remaining_hours_max == 95
    assert result.sources


@pytest.mark.parametrize("field", ["cooked_at", "room_minutes", "ambient_max_c", "history_complete",
    "cold_chain_confirmed", "fully_cooked_confirmed", "ordinary_cooked_dish_confirmed", "spoilage_reported", "handling_pattern"])
def test_missing_history_returns_input_gap(request_data, field):
    request_data["leftover_history"][field] = None
    result = assess(request_data)
    assert result.decision == "needs_input"
    assert f"leftover_history.{field}" in result.missing_fields
    assert result.recommended_use_by_max is None


def test_excess_room_time_is_not_fixed_by_fridge(request_data):
    request_data["leftover_history"].update(cooked_at="2026-11-08T15:00:00+08:00", room_minutes=180)
    assert assess(request_data).decision == "do_not_store"


def test_high_temperature_uses_shorter_limit(request_data):
    request_data["leftover_history"].update(ambient_max_c="35", room_minutes=60)
    assert assess(request_data).decision == "do_not_store"


def test_reported_spoilage_wins_over_missing_info(request_data):
    request_data["leftover_history"] = {"spoilage_reported": True}
    assert assess(request_data).decision == "do_not_store"


def test_refrigerating_again_does_not_reset_window(request_data):
    request_data["leftover_history"]["cooked_at"] = "2026-11-04T18:00:00+08:00"
    request_data["stored_at"] = "2026-11-08T18:59:00+08:00"
    assert assess(request_data).decision == "do_not_store"


def test_warm_fridge_needs_equipment_correction(request_data):
    request_data["temperature_c"] = "8"
    result = assess(request_data)
    assert result.decision == "needs_input"
    assert "suitable_storage_temperature" in result.missing_fields


def test_uncovered_prior_history_not_assumed_safe(request_data):
    request_data["leftover_history"]["handling_pattern"] = "other"
    assert assess(request_data).decision == "needs_input"


def test_special_food_not_given_general_leftover_window(request_data):
    request_data["leftover_history"]["ordinary_cooked_dish_confirmed"] = False
    result = assess(request_data)
    assert result.decision == "needs_input"
    assert result.recommended_use_by_max is None


def test_freezer_has_no_invented_expiry_date(request_data):
    request_data.update(storage="freezer", temperature_c="-18")
    result = assess(request_data)
    assert result.decision == "conditional_storage"
    assert result.recommended_use_by_max is None
    assert "freezer_quality_duration_reference" in result.missing_fields


def test_contradictory_room_duration_rejected(request_data):
    request_data["leftover_history"]["room_minutes"] = 100
    with pytest.raises(ValueError):
        AnalysisInput.model_validate(request_data)


def test_future_cooking_rejected(request_data):
    request_data["leftover_history"]["cooked_at"] = "2026-11-09T18:00:00+08:00"
    with pytest.raises(ValueError):
        AnalysisInput.model_validate(request_data)


def test_analysis_keeps_nutrition_missing_separate(request_data):
    state = build_analysis_agent(build_catalog_tools(Catalog())).invoke({"input": request_data})
    result = state["result"]
    assert result.leftover_advice.decision == "conditional_storage"
    assert result.nutrition_for_weight is None
    assert "nutrition_reference" in result.missing_fields
    assert "storage_reference" not in result.missing_fields


@pytest.mark.parametrize("confirmed,expected", [(True, "leftover"), (None, "unknown")])
def test_prepared_dish_is_one_item_and_requires_confirmation(workspace, confirmed, expected):
    image = workspace.root / "test.png"
    Image.new("RGB", (10, 10), "red").save(image)
    class Provider:
        mode = "test"
        def describe(self, image, prompt):
            content = {"foods": [{"food_name": "西红柿炒鸡蛋", "category": "熟菜",
                "food_form": "prepared_dish", "visible_ingredients": ["西红柿", "鸡蛋"],
                "count": None, "status": "identified", "alternatives": [], "reason": "人工测试输入"}]}
            return ProviderReply(json.dumps(content, ensure_ascii=False), "test-model", "test", datetime.now(UTC))
    request = {"request_id": "r1", "task_id": "t1", "event_id": "e1", "observed_event_version": 1,
        "inference_run_id": "i1", "images": [{"frame_id": "f1", "media_ref": "m1",
        "sha256": hashlib.sha256(image.read_bytes()).hexdigest()}]}
    result = build_vision_agent(Provider(), workspace).invoke({"input": {
        "request": request, "local_images": {"m1": image}, "confirmed_leftover": confirmed}})["result"]
    assert len(result.response.items) == 1
    assert result.response.items[0].name == "番茄炒蛋"
    assert result.response.items[0].category == expected
    assert result.response.items[0].quantity is None
    assert result.foods[0].visible_ingredients == ["番茄", "鸡蛋"]
