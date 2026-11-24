"""将③当次条件明确传入④；由 A 在 R02 同一轮装配时调用。"""

from copy import deepcopy

from fridge_agents.orchestration.meal import MealInput


def apply_current_conditions(value: MealInput, health_state: dict) -> MealInput:
    if health_state["request"] != value.request:
        raise ValueError("画像提取与用餐请求不属于同一轮")
    if (
        health_state["context"] is None
        or health_state["context"].context_id != value.request.context_id
    ):
        raise ValueError("画像提取缺少本轮可信上下文")
    result = health_state["result"]
    if result.error is not None or result.missing_fields:
        raise ValueError("画像提取未完成，须先失败处理或在原任务补问")
    conditions = deepcopy(value.conditions)
    current = health_state.get("current_conditions", {})
    planning = conditions.setdefault("c_planning", {})
    for name in ("excluded_foods", "preferences"):
        planning[name] = list(
            dict.fromkeys([*planning.get(name, []), *current.get(name, [])])
        )
    return MealInput.model_validate({**value.model_dump(), "conditions": conditions})
