"""①质量约束回归；合成色块与 Stub 不代表真实识图成功。"""

import hashlib
import json
import runpy
from pathlib import Path
from datetime import UTC, datetime

import pytest
from PIL import Image
from pydantic import ValidationError

from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.normalization import normalize_food, normalize_name
from fridge_agents.vision.providers import ProviderReply
from fridge_agents.vision.schemas import Food


def food(**changes):
    value = dict(food_name="西红柿", category="蔬菜", food_form="ingredient", count=2,
                 status="identified", alternatives=[], reason="显式测试输入")
    value.update(changes)
    return value


@pytest.fixture
def run_case(workspace):
    image = workspace.root / "quality.png"
    Image.new("RGB", (12, 12), "green").save(image)
    request = dict(request_id="r1", task_id="t1", event_id="e1", observed_event_version=1,
                   inference_run_id="i1", images=[dict(frame_id="f1", media_ref="m1",
                   sha256=hashlib.sha256(image.read_bytes()).hexdigest())])

    def invoke(foods, confirmed=None, mode="test"):
        class Provider:
            def describe(self, image, prompt):
                return ProviderReply(json.dumps({"foods": foods}, ensure_ascii=False),
                                     "test-model", "test-request", datetime(2000, 1, 1, tzinfo=UTC))
        provider = Provider()
        provider.mode = mode
        state = build_vision_agent(provider, workspace).invoke({"input": {
            "request": request, "local_images": {"m1": image}, "confirmed_leftover": confirmed}})
        return state["result"], request, image
    return invoke


def test_original_name_and_ingredient_audit_survive_normalization(run_case):
    dish = food(food_name="西红柿炒鸡蛋", category="熟菜", food_form="prepared_dish",
                count=None, visible_ingredients=["西红柿", "鸡蛋", "番茄"])
    result, _, _ = run_case([dish])
    item = result.foods[0]
    assert (item.raw_model_name, item.standard_name, item.food_name) == ("西红柿炒鸡蛋", "番茄炒蛋", "番茄炒蛋")
    assert item.normalization.basis == "exact_alias"
    assert item.normalization.rule_id
    assert item.raw_visible_ingredients == ["西红柿", "鸡蛋", "番茄"]
    assert item.visible_ingredients == ["番茄", "鸡蛋"]
    assert normalize_food(item) == item
    assert result.provenance.model_request_id == "test-request"
    assert len(result.provenance.prompt_sha256) == 64


@pytest.mark.parametrize("name", ["菠菜", "小白菜", "油麦菜", "生菜", "番茄"])
def test_normalization_does_not_merge_similar_foods(name):
    value = normalize_name(name)
    assert value.standard == name
    assert value.basis == "unchanged"


@pytest.mark.parametrize("changes", [
    {"category": "不确定"}, {"alternatives": ["小白菜"]},
    {"food_form": "prepared_dish", "count": None},
    {"visible_ingredients": [" "]}, {"alternatives": [""]},
    {"category": "熟菜", "food_form": "ingredient"},
])
def test_semantic_conflicts_fail_without_r01(changes, run_case):
    result, _, _ = run_case([food(**changes)])
    assert result.error.code == "INVALID_MODEL_JSON"
    assert result.response is None


def test_uncertainty_has_no_standard_identity_and_preserves_guidance(run_case):
    result, _, _ = run_case([food(food_name="不确定", category="不确定", status="uncertain",
        count=None, alternatives=["菠菜", "小白菜"], evidence_gaps=["叶柄连接处被遮挡"],
        reshoot_hint="展开叶片并补拍叶柄连接处")])
    assert result.foods[0].standard_name is None
    assert result.foods[0].evidence_gaps == ["叶柄连接处被遮挡"]
    assert result.response.items[0].name is None
    assert result.response.state == "needs_input"


def test_dish_overlap_is_flagged_without_automatic_deletion(run_case):
    dish = food(food_name="番茄炒蛋", category="熟菜", food_form="prepared_dish", count=None,
                visible_ingredients=["西红柿", "鸡蛋"])
    result, _, _ = run_case([dish, food()], confirmed=True)
    assert len(result.response.items) == 2
    assert result.review_issues[0].food_indices == [0, 1]
    assert all("item_separation" in item.information_gaps for item in result.response.items)
    assert all(item.quantity is None for item in result.response.items)
    assert result.response.state == "needs_input"


@pytest.mark.parametrize("confirmed,needs_confirmation", [(None, True), (False, False), (True, False)])
def test_explicit_leftover_denial_is_not_missing_confirmation(run_case, confirmed, needs_confirmation):
    result, _, _ = run_case([food(food_name="番茄炒蛋", category="熟菜",
        food_form="prepared_dish", count=None)], confirmed)
    assert ("leftover_confirmation" in result.response.missing_fields) == needs_confirmation
    assert result.response.items[0].category == ("leftover" if confirmed is True else "unknown")


def test_multiple_dishes_do_not_share_one_confirmation(run_case):
    dishes = [food(food_name=name, category="熟菜", food_form="prepared_dish", count=None)
              for name in ["番茄炒蛋", "清炒白菜"]]
    result, _, _ = run_case(dishes, True)
    assert "leftover_confirmation_scope" in result.response.missing_fields
    assert all(item.category == "unknown" for item in result.response.items)


def test_unrelated_multiple_foods_are_not_merged(run_case):
    result, _, _ = run_case([food(), food(food_name="苹果", category="水果", count=1)])
    assert [item.name for item in result.response.items] == ["番茄", "苹果"]
    assert [item.quantity for item in result.response.items] == ["2", "1"]
    assert result.response.state == "identified"


def test_mapping_failure_is_structured(run_case, monkeypatch):
    def invalid(*args):
        raise ValueError("sensitive-provider-detail")
    monkeypatch.setattr("fridge_agents.vision.graph.map_observation", invalid)
    result, _, _ = run_case([food()])
    assert result.error.code == "INVALID_R01_MAPPING"
    assert result.response is None
    assert "sensitive-provider-detail" not in result.model_dump_json()


def test_replay_does_not_use_legacy_file_time(run_case):
    result, _, _ = run_case([food()], mode="replay")
    assert result.mode == "replay"
    assert result.response.completed_at.year >= 2026
    assert result.provenance.timestamp_basis == "replayed_at"
    assert result.provenance.prompt_applied is False
    assert result.provenance.original_completed_at is None


def test_saved_evaluation_counts_failures_and_keeps_modes_separate(run_case, workspace):
    from fridge_agents.vision.evaluation import EvaluationManifest, evaluate_saved
    result, request, image = run_case([food()])
    prediction = workspace.root / "saved.json"
    prediction.write_text(json.dumps({"request": request, "result": result.model_dump(mode="json")}), encoding="utf-8")
    base = dict(split="development", group="fresh", expected_mode="test", image=image,
                image_sha256=request["images"][0]["sha256"], prediction=prediction,
                expected_names=["番茄"], expected_state="identified", annotation_source="人工测试标注",
                permission="合成色块，无用户资料")
    manifest = EvaluationManifest(version="fixture-1", data_kind="fixture", cases=[
        dict(base, case_id="correct"), dict(base, case_id="wrong", expected_names=["苹果"]),
        dict(base, case_id="missing", prediction=workspace.root / "missing.json")])
    report = evaluate_saved(manifest, workspace)
    assert report["external_requests"] == 0
    assert [row["names_exact"] for row in report["cases"]] == [True, False, False]
    assert [row["valid"] for row in report["cases"]] == [True, True, False]
    assert all(summary["mode"] != "live" for summary in report["summaries"])
    assert report["summaries"][0]["cases"] == 3
    assert report["summaries"][0]["names_exact_rate"] == pytest.approx(1 / 3)
    with pytest.raises(ValidationError, match="同一图片"):
        EvaluationManifest(version="leaked", data_kind="fixture", cases=[
            dict(base, case_id="dev"), dict(base, case_id="holdout", split="holdout")])


def test_raw_food_model_rejects_program_assigned_audit_fields():
    with pytest.raises(ValidationError):
        Food.model_validate(food(raw_model_name="fake"))


def test_evaluation_entry_writes_report_and_refuses_overwrite(run_case, workspace, monkeypatch):
    result, request, image = run_case([food()])
    prediction = workspace.root / "prediction.json"
    prediction.write_text(json.dumps({"request": request, "result": result.model_dump(mode="json")}), encoding="utf-8")
    manifest = workspace.root / "manifest.json"
    manifest.write_text(json.dumps({"version": "fixture-1", "data_kind": "fixture", "cases": [{
        "case_id": "fixture-1", "split": "development", "group": "fresh", "expected_mode": "test", "image": str(image),
        "image_sha256": request["images"][0]["sha256"], "prediction": str(prediction),
        "expected_names": ["番茄"], "expected_state": "identified", "annotation_source": "人工测试",
        "permission": "合成色块"}]}), encoding="utf-8")
    output = workspace.root / "report.json"
    monkeypatch.setattr("sys.argv", ["evaluate_vision", "--workspace", str(workspace.root),
        "--manifest", str(manifest), "--output", str(output)])
    entry = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/evaluate_vision.py"))
    assert entry["main"]() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["data_kind"] == "fixture"
    assert report["summaries"][0]["mode"] == "test"
    before = output.read_bytes()
    with pytest.raises(ValueError, match="新文件"):
        entry["main"]()
    assert output.read_bytes() == before


def test_result_cannot_mix_failure_with_success(run_case):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food()])
    values = result.model_dump()
    values["error"] = {"code": "FAILED", "message": "测试错误"}
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)


def test_evaluation_rejects_wrong_mode_and_preserves_failure_denominator(run_case, workspace):
    from fridge_agents.vision.evaluation import EvaluationManifest, evaluate_saved
    result, request, image = run_case([food()])
    prediction = workspace.root / "mode.json"
    prediction.write_text(json.dumps({"request": request, "result": result.model_dump(mode="json")}), encoding="utf-8")
    manifest = EvaluationManifest(version="mode-check", data_kind="annotated_images", cases=[{
        "case_id": "mode-check", "split": "holdout", "group": "fresh", "expected_mode": "live",
        "image": image, "image_sha256": request["images"][0]["sha256"], "prediction": prediction,
        "expected_names": ["番茄"], "expected_state": "identified", "annotation_source": "测试标注",
        "permission": "合成色块"}])
    report = evaluate_saved(manifest, workspace)
    assert report["cases"][0]["valid"] is False
    assert report["summaries"][0]["names_exact_rate"] == 0
    assert report["summaries"][0]["cases"] == 1


def test_evaluation_does_not_average_different_prompt_versions(run_case, workspace):
    from fridge_agents.vision.evaluation import EvaluationManifest, evaluate_saved
    result, request, image = run_case([food()])
    cases = []
    for index, version in enumerate(["prompt-a", "prompt-b"]):
        values = result.model_dump(mode="json")
        values["provenance"]["prompt_version"] = version
        prediction = workspace.root / f"variant-{index}.json"
        prediction.write_text(json.dumps({"request": request, "result": values}), encoding="utf-8")
        cases.append(dict(case_id=f"variant-{index}", split="development", group="fresh", expected_mode="test",
            image=image, image_sha256=request["images"][0]["sha256"], prediction=prediction,
            expected_names=["番茄"], expected_state="identified", annotation_source="测试标注", permission="合成色块"))
    report = evaluate_saved(EvaluationManifest(version="variants", data_kind="fixture", cases=cases), workspace)
    assert report["summaries"][0]["mixed_versions"] is True
    assert report["summaries"][0]["names_exact_rate"] is None


@pytest.mark.parametrize("change", ["short_foods", "short_items", "swapped_items", "swapped_foods"])
def test_result_rejects_broken_position_pairing(run_case, change):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food(), food(food_name="苹果", category="水果", count=1)])
    values = result.model_dump(mode="json")
    if change == "short_foods":
        values["foods"].pop()
    elif change == "short_items":
        values["response"]["items"].pop()
    elif change == "swapped_items":
        values["response"]["items"].reverse()
    else:
        values["foods"].reverse()
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)


@pytest.mark.parametrize("index", [-1, 2, True, "0", 0.0])
def test_result_rejects_invalid_review_position(run_case, index):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food(), food(food_name="苹果", category="水果")])
    values = result.model_dump(mode="json")
    values["review_issues"] = [{"code": "item_separation", "food_indices": [index], "message": "测试"}]
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)


@pytest.mark.parametrize("change", ["named_unknown", "missing_name_gap", "missing_category_gap", "wrong_state", "top_gap"])
def test_unknown_item_cannot_be_upgraded_or_lose_gaps(run_case, change):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food(food_name="不确定", category="不确定", status="uncertain", count=None)])
    values = result.model_dump(mode="json")
    item = values["response"]["items"][0]
    if change == "named_unknown":
        item["name"] = "菠菜"
    elif change == "missing_name_gap":
        item["information_gaps"].remove("name")
    elif change == "missing_category_gap":
        item["information_gaps"].remove("category")
    elif change == "wrong_state":
        values["response"]["state"] = "identified"
    else:
        values["response"]["missing_fields"] = []
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)


@pytest.mark.parametrize("change", ["review_missing", "wrong_index", "quantity_restored", "wrong_count", "wrong_unit"])
def test_review_pairing_and_conservative_quantity_cannot_be_bypassed(run_case, change):
    from fridge_agents.vision.schemas import VisionResult
    dish = food(food_name="番茄炒蛋", category="熟菜", food_form="prepared_dish", count=None,
                visible_ingredients=["番茄"])
    result, _, _ = run_case([dish, food()], confirmed=True)
    values = result.model_dump(mode="json")
    if change == "review_missing":
        values["review_issues"] = []
    elif change == "wrong_index":
        values["review_issues"][0]["food_indices"] = [0]
    elif change == "quantity_restored":
        item = values["response"]["items"][1]
        item.update(quantity="2", unit="piece")
        item["information_gaps"].remove("quantity")
    else:
        # 非冲突的已识别食品也不得随意修改观察个数或单位。
        result, _, _ = run_case([food()])
        values = result.model_dump(mode="json")
        values["response"]["items"][0]["quantity" if change == "wrong_count" else "unit"] = (
            "3" if change == "wrong_count" else "g")
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)


def test_valid_empty_unknown_and_conservative_observations_roundtrip(run_case):
    from fridge_agents.vision.schemas import VisionResult
    for foods in [[], [food(count=None)], [food(food_name="不确定", category="不确定",
            status="uncertain", count=None)], [food(), food(food_name="苹果", category="水果")]]:
        result, _, _ = run_case(foods)
        assert result.error is None
        assert VisionResult.model_validate_json(result.model_dump_json()) == result
    result, _, _ = run_case([food()])
    values = result.model_dump(mode="json")
    values["response"]["items"][0].update(quantity=None, unit=None, information_gaps=["quantity"])
    values["response"].update(state="needs_input", missing_fields=["quantity"])
    assert VisionResult.model_validate(values).foods[0].count == 2


def test_graph_turns_result_consistency_failure_into_structured_error(run_case, monkeypatch):
    from fridge_agents.vision.mapping import map_observation
    def swapped(*args):
        observation, issues = map_observation(*args)
        observation.items.reverse()
        return observation, issues
    monkeypatch.setattr("fridge_agents.vision.graph.map_observation", swapped)
    result, _, _ = run_case([food(), food(food_name="苹果", category="水果")])
    assert result.error.code == "INVALID_R01_MAPPING"
    assert result.response is None


def test_same_name_is_not_physical_identity_verification(run_case):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food(), food()])
    values = result.model_dump(mode="json")
    values["response"]["items"].reverse()
    # 同名同结构项无法靠这些约束区分，固定产物与物理关联仍由后端核验。
    assert VisionResult.model_validate(values).response.state == "identified"


@pytest.mark.parametrize("mode", ["test", "replay"])
def test_mapping_version_tracks_current_processing_without_changing_request(run_case, mode):
    from fridge_agents.vision.mapping import MAPPING_VERSION
    result, request, _ = run_case([food()], mode=mode)
    assert result.provenance.mapping_version == MAPPING_VERSION
    assert result.response.observed_event_version == request["observed_event_version"]
    assert result.response.inference_run_id == request["inference_run_id"]
    assert result.provenance.model_request_id == "test-request"
    assert result.provenance.prompt_version
    assert result.provenance.normalization_version


def test_legacy_mapping_version_stays_unknown(run_case):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food()])
    values = result.model_dump(mode="json")
    del values["provenance"]["mapping_version"]
    parsed = VisionResult.model_validate(values)
    assert parsed.provenance.mapping_version is None
    assert VisionResult.model_validate_json(parsed.model_dump_json()).provenance.mapping_version is None


@pytest.mark.parametrize("previous_version", [None, "previous-mapping"])
def test_evaluation_keeps_unknown_and_different_mapping_versions_separate(run_case, workspace, previous_version):
    from fridge_agents.vision.evaluation import EvaluationManifest, evaluate_saved
    result, request, image = run_case([food()])
    cases = []
    for index in range(2):
        values = result.model_dump(mode="json")
        if index == 0:
            if previous_version is None:
                del values["provenance"]["mapping_version"]
            else:
                values["provenance"]["mapping_version"] = previous_version
        prediction = workspace.root / f"mapping-{index}.json"
        prediction.write_text(json.dumps({"request": request, "result": values}), encoding="utf-8")
        cases.append(dict(case_id=f"mapping-{index}", split="development", group="fresh", expected_mode="test",
            image=image, image_sha256=request["images"][0]["sha256"], prediction=prediction,
            expected_names=["番茄"], expected_state="identified", annotation_source="模拟测试", permission="合成色块"))
    report = evaluate_saved(EvaluationManifest(version="mapping-fixture", data_kind="fixture", cases=cases), workspace)
    assert report["cases"][0]["mapping_version"] == previous_version
    assert report["summaries"][0]["mixed_versions"] is True
    assert report["summaries"][0]["names_exact_rate"] is None


@pytest.mark.parametrize("change", ["raw_name", "normalized_name", "trace_target", "raw_ingredient", "ingredient_target"])
def test_observation_rejects_inconsistent_name_evidence(run_case, change):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food(visible_ingredients=["西红柿"])])
    values = result.model_dump(mode="json")
    item = values["foods"][0]
    if change == "raw_name":
        item["raw_model_name"] = "苹果"
    elif change == "normalized_name":
        item["food_name"] = "苹果"
    elif change == "trace_target":
        item["normalization"]["standard"] = "苹果"
    elif change == "raw_ingredient":
        item["raw_visible_ingredients"] = []
    else:
        item["ingredient_normalizations"][0]["standard"] = "苹果"
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)


def test_catalog_blocks_inconsistent_raw_name_before_query(run_case):
    from fridge_agents.vision.catalog import lookup_foods
    result, _, _ = run_case([food()])
    result.foods[0].raw_model_name = "苹果"
    def query(**kwargs):
        pytest.fail("不一致的原名不应进入目录查询")
    with pytest.raises(ValidationError):
        lookup_foods(result, query=query, decode=lambda value: value)


@pytest.mark.parametrize("changes", [
    {"basis": "unchanged"}, {"rule_id": None},
    {"basis": "uncertain", "rule_id": None},
])
def test_name_rule_basis_cannot_misrepresent_conversion(run_case, changes):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food()])
    values = result.model_dump(mode="json")
    values["foods"][0]["normalization"].update(changes)
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)


def test_provenance_rule_version_must_match_observation(run_case):
    from fridge_agents.vision.schemas import VisionResult
    result, _, _ = run_case([food()])
    values = result.model_dump(mode="json")
    values["provenance"]["normalization_version"] = "different-rules"
    with pytest.raises(ValidationError):
        VisionResult.model_validate(values)
