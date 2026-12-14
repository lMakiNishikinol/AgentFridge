"""用模型抽取当次条件，替代正则解析中文表达。

正则只能覆盖有限说法（「我一个人」「就我吃」「只有我」「单人份」……），
中文表达无法穷举，因此这里改由结构化模型判断，程序只做类型校验与合并。
模型不可用或超时时退化为空条件（不猜、不伪造），由规划节点继续补问。
"""

from collections.abc import Callable
from functools import lru_cache
from typing import Literal

from pydantic import Field

from fridge_bridge.business import Name, Text
from fridge_bridge.contracts import DTO

from fridge_agents.planning.models import StructuredModel

PROMPT = """你是智能冰箱的条件抽取节点。只做抽取，不回答用户问题、不生成建议。
输入包含用户当前这句话和同一会话的历史原话（可能为空）。
请输出用户明确表达过的当次用餐条件；没说过的字段留空，不要推测、不要补默认值。

字段说明：
- people：人数（“我一个人/就我吃/只有我/单人份”都等于 1）。
- available_equipment：明确提到拥有的厨具（炒锅、电饭煲、汤锅、蒸锅、烤箱、微波炉、空气炸锅、高压锅等）；
  “厨具啥都有/都齐全”可输出常用厨具清单；只说“有锅”给炒锅、汤锅。
- excluded_foods：明确不吃/过敏/忌口的食材。
- dishes：用户明确点名想做或想吃的菜名；只提食材时不要猜成菜名。
- meal_time：早餐/午餐/晚餐/夜宵，未提到留空。
- max_minutes：明确给出的时间上限（分钟）。
- allow_shopping：只有用户明确表示可以买/可以补购才为 true；明确说不买/只用现有的为 false；未提到留空。
- mode：复热/剩菜改造/新做，未提到留空。
历史与当前冲突时，以当前这句话为准。"""


class ConditionExtraction(DTO):
    people: int | None = Field(default=None, ge=1, le=100)
    available_equipment: list[Name] | None = Field(default=None, max_length=30)
    excluded_foods: list[Name] | None = Field(default=None, max_length=100)
    dishes: list[Name] | None = Field(default=None, max_length=20)
    meal_time: Literal["早餐", "午餐", "晚餐", "夜宵"] | None = None
    max_minutes: int | None = Field(default=None, ge=1, le=1440)
    allow_shopping: bool | None = None
    mode: Literal["new", "reheat", "remix"] | None = None


class ConditionExtractionInput(DTO):
    """送进结构化模型的唯一输入形状；历史原话不在调用处临时拼字符串。"""

    history: list[Text] = Field(default_factory=list, max_length=100)
    current: Text


def _to_conditions(extraction: ConditionExtraction) -> dict:
    planning_fields = (
        "people",
        "available_equipment",
        "excluded_foods",
        "dishes",
        "meal_time",
        "max_minutes",
        "allow_shopping",
    )
    planning = {
        key: getattr(extraction, key)
        for key in planning_fields
        if key in extraction.model_fields_set and getattr(extraction, key) is not None
    }
    conditions: dict = {"c_planning": planning} if planning else {}
    if "mode" in extraction.model_fields_set and extraction.mode is not None:
        conditions["c_workflow"] = {"mode": extraction.mode}
    return conditions


def build_condition_extractor(
    model: StructuredModel | None = None,
) -> Callable[[list[str]], dict]:
    """返回 `(历史原话 + 当前原话) -> conditions`；模型不可用时给空条件。"""
    if model is None:
        from fridge_agents.orchestration.health import JsonChatModel, build_chat

        model = JsonChatModel(build_chat(json_mode=True))

    def extract(texts: list[str]) -> dict:
        try:
            payload = ConditionExtractionInput.model_validate(
                {
                    "history": [text for text in texts[:-1] if text],
                    "current": texts[-1] if texts else "",
                }
            )
            raw = model(
                ConditionExtraction,
                PROMPT,
                payload.model_dump(mode="json"),
            )
            extraction = ConditionExtraction.model_validate(raw)
            provided = (
                raw.model_fields_set if isinstance(raw, ConditionExtraction) else set(raw)
            )
            conditions = _to_conditions(extraction)
            planning = conditions.get("c_planning", {})
            mapping = {
                "people": "people",
                "available_equipment": "available_equipment",
                "excluded_foods": "excluded_foods",
                "dishes": "dishes",
                "meal_time": "meal_time",
                "max_minutes": "max_minutes",
                "allow_shopping": "allow_shopping",
            }
            planning = {
                **planning,
                **{
                    mapping[key]: getattr(extraction, key)
                    for key in provided & mapping.keys()
                    if getattr(extraction, key) is not None
                },
            }
            if planning:
                conditions["c_planning"] = planning
            return conditions
        except Exception:  # noqa: BLE001 -- 抽取失败不阻断主流程
            return {}

    return extract


@lru_cache(maxsize=1)
def default_extractor() -> Callable[[list[str]], dict]:
    return build_condition_extractor()


def extract_conditions(texts: list[str]) -> dict:
    try:
        return default_extractor()(texts)
    except Exception:  # noqa: BLE001 -- 模型装配失败也等同于本轮未抽到条件
        return {}
