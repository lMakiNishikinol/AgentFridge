"""将①内部观察映射到既有 R01；冲突只标记补问，不自动删除或合并物体。"""

from fridge_bridge.vision import VisionObservation, validate_observation

from fridge_agents.vision.schemas import ObservedFood, ReviewIssue, VisionInput

# 仅标识①的复核／R01 映射规则，不是事件版本或后端产物版本。
MAPPING_VERSION = "vision-r01-1"


def review_foods(foods: list[ObservedFood], confirmed_leftover: bool | None) -> list[ReviewIssue]:
    issues = []
    dishes = [i for i, food in enumerate(foods) if food.food_form == "prepared_dish"]
    for index in dishes:
        ingredients = set(foods[index].visible_ingredients)
        overlaps = [i for i, food in enumerate(foods)
                    if i != index and food.food_form != "prepared_dish"
                    and food.standard_name in ingredients]
        if overlaps:
            issues.append(ReviewIssue(code="item_separation", food_indices=[index, *overlaps],
                message="熟菜原料与独立食品名称重叠；请确认是否为盘外独立食材，未自动合并或删除。"))
    if confirmed_leftover is True and len(dishes) > 1:
        issues.append(ReviewIssue(code="leftover_confirmation_scope", food_indices=dishes,
            message="图片中有多道熟菜，请逐项确认剩菜身份；请求级确认暂不批量应用。"))
    return issues


def map_observation(value: VisionInput, foods: list[ObservedFood], reply, mode: str):
    issues = review_foods(foods, value.confirmed_leftover)
    items, missing = [], set()
    for index, food in enumerate(foods):
        known = food.status == "identified"
        dish = food.food_form == "prepared_dish"
        category = ({"蔬菜": "fresh", "水果": "fresh", "零食": "snack"}
                    .get(food.category, "unknown") if known else "unknown")
        local_issues = [issue.code for issue in issues if index in issue.food_indices]
        if dish:
            category = ("leftover" if known and value.confirmed_leftover is True
                        and "leftover_confirmation_scope" not in local_issues else "unknown")
        gaps = [] if known else ["name"]
        if dish and value.confirmed_leftover is None:
            gaps.append("leftover_confirmation")
        if category == "unknown":
            gaps.append("category")
        quantity = None if "item_separation" in local_issues else food.count
        if quantity is None:
            gaps.append("quantity")
        gaps.extend(local_issues)
        missing.update(gaps)
        items.append({"name": food.standard_name if known else None, "category": category,
                      "quantity": str(quantity) if quantity is not None else None,
                      "unit": "piece" if quantity is not None else None,
                      "evidence_frame_ids": [value.request.images[0].frame_id],
                      "information_gaps": gaps, "label_evidence": []})
    observation = VisionObservation.model_validate({
        "event_id": value.request.event_id,
        "observed_event_version": value.request.observed_event_version,
        "inference_run_id": value.request.inference_run_id,
        "state": "no_food_evidence" if not items else "needs_input" if missing else "identified",
        "items": items, "missing_fields": sorted(missing),
        "provider_ref": f"bailian-cli:{mode}", "provider_version": reply.model,
        "completed_at": reply.completed_at,
    })
    validate_observation(value.request, observation)
    return observation, issues
