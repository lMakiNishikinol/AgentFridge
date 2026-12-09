"""Select one actionable question for the caller's current analysis turn."""

from dataclasses import dataclass
from typing import Literal

from .schemas import AnalysisInput, AnalysisResult


@dataclass(frozen=True)
class AnalysisQuestion:
    field: Literal["food_state", "nutrition_record_id", "weight_g", "storage", "opened"]
    text: str
    choices: tuple[str, ...] = ()


_FOOD_STATE = {"生鲜": "raw", "熟食": "cooked", "包装": "packaged"}
_STORAGE = {"冷藏": "fridge", "冷冻": "freezer", "室温": "room"}
_OPENED = {"已开封": True, "未开封": False}


def next_analysis_question(request: AnalysisInput, result: AnalysisResult) -> AnalysisQuestion | None:
    if result.request_id != request.request_id or result.status != "needs_input" or result.error:
        return None
    missing = set(result.missing_fields)
    if "food_state" in missing and request.food_state is None:
        return AnalysisQuestion("food_state", "这是生鲜食材、熟食还是包装食品？", tuple(_FOOD_STATE))
    if "nutrition_record_id" in missing:
        if not result.nutrition_candidates:
            return None
        return AnalysisQuestion("nutrition_record_id", "请从当前候选记录中选择适用条目。")
    if "weight_g" in missing and request.weight_g is None and result.nutrition_per_100g is not None:
        return AnalysisQuestion("weight_g", "这份食品重多少克？不知道也可以。")
    if "storage" in missing and request.storage is None:
        return AnalysisQuestion("storage", "这份食品保存在哪里？", tuple(_STORAGE))
    if "opened" in missing and request.opened is None:
        return AnalysisQuestion("opened", "包装已经开封了吗？", tuple(_OPENED))
    return None


def apply_analysis_answer(
    request: AnalysisInput, result: AnalysisResult, field: str, answer: str | None,
) -> AnalysisInput | None:
    """Prepare one follow-up input. A None answer closes without recalculation."""
    current = next_analysis_question(request, result)
    if current is None or current.field != field:
        raise ValueError("Reply does not match the current analysis question")
    if field == "weight_g":
        raise ValueError("Weight replies use submit_weight_reply")
    if answer is None:
        return None
    if field == "nutrition_record_id":
        if answer not in result.nutrition_candidates:
            raise ValueError("The nutrition record is not a current candidate")
        value = answer
    else:
        choices = {"food_state": _FOOD_STATE, "storage": _STORAGE, "opened": _OPENED}[field]
        if answer not in choices:
            raise ValueError("Reply is outside the current question choices")
        value = choices[answer]
    return AnalysisInput.model_validate(request.model_dump() | {field: value})
