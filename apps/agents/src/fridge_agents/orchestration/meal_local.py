"""④饮食建议的本地实现：查询构造、必要条件核对与真实模型候选内规划。

模型直接走 DeepSeek 的 OpenAI 兼容接口（`POST /chat/completions`）。不复用
`deploy.models.BailianHttpConnection`：它的 `service_origin` 只放行北京百炼业务空间域名，
无法指向 `api.deepseek.com`；`deploy/` 也不在本次改动范围内。密钥只从环境变量读取。

约定：

- 检索候选来自 A 的 `POST /v1/recipes/search`。模型只在候选内判断可行性与排序，
  不允许新增候选之外的菜谱。
- 模型输出必须是单个 JSON 对象。结构不符、`recipe_id` 越界或重复即失败，由
  `meal.build_meal_graph` 的 `plan` 节点转成 `MEAL_PLANNING_FAILED`。不做兜底替换，
  避免把越界引用悄悄换成别的菜谱。
- 缺料单列在 `MealOption.additional_ingredients`，并在回复里点名；无可行候选时只
  说明缺口，不硬凑方案。
- 装配入口 `build_meal_services()` 支持零参数注入：
  `AGENTFRIDGE_MEAL_SERVICES=fridge_agents.orchestration.meal_local:build_meal_services`。

环境变量（密钥不落代码、不进日志）：

- `DEEPSEEK_BASE_URL`（默认 `https://api.deepseek.com/v1`）、`DEEPSEEK_MODEL`
  （默认 `deepseek-flash`）、`DEEPSEEK_API_KEY`（必填）、`DEEPSEEK_TIMEOUT`。
- T01 上下文：`AGENTFRIDGE_MCP_ENDPOINT`、`AGENTFRIDGE_MCP_TOKEN`、
  `AGENTFRIDGE_MCP_PROTOCOL_VERSION`、`AGENTFRIDGE_MCP_TIMEOUT`、
  `AGENTFRIDGE_TOOL_STATE_DIR`。
- 菜谱检索：`AGENTFRIDGE_RECIPE_SEARCH_URL`（回退 `AGENTFRIDGE_RAG_URL`）与
  `AGENTFRIDGE_RECIPE_SEARCH_TOKEN`（回退 `RAG_API_TOKEN`）。
"""

import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from functools import cache, partial
from pathlib import Path
from typing import Literal

import httpx
from fridge_bridge.business import (
    ContextResult,
    Ingredient,
    MealOption,
    MealPayload,
    Name,
    ProposalCreate,
    Text,
)
from fridge_bridge.contracts import DTO
from pydantic import Field, SecretStr, ValidationError, model_validator

from fridge_agents import observability
from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.transport.adapters import RecipeSearchClient, StreamableMCPClient, ToolExecutor
from fridge_agents.orchestration.meal import MealInput, MealServices, RecipeSearchData, ScopedRead
from fridge_agents.orchestration.prompts import STRUCTURED_DISCIPLINE
from fridge_agents.orchestration.tools import PlanningResult

Chat = Callable[[str], str]

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-flash"
CHAT_PATH = "/chat/completions"

MAX_QUERY_CHARS = 2000
MAX_PROMPT_CHARS = 14000
MAX_CANDIDATE_STEPS = 6
MAX_CANDIDATE_MATERIALS = 12
# 提示词里只放前 3 条候选：候选太多会挤占推理预算，deepseek-flash 会把 token 花在
# 推理上、正文返回空（实测 "模型回复为空"）。
MAX_PROMPT_CANDIDATES = 3
MAX_STOCK_ITEMS = 40

# 影响可用性的必要条件：人数、餐次、明确忌口。
SERVINGS_KEYS = ("servings", "people", "diners")
MEAL_KEYS = ("meal_time", "meal_period", "meal")
EXCLUDE_KEYS = ("excluded_foods", "avoid", "taboo", "restrictions")

# 其余当次条件直接进检索文本，不进补问。
CONDITION_LABELS = {
    "cuisine": "菜系",
    "preference": "口味",
    "cooking_method": "做法",
    "equipment": "厨具",
    "max_minutes": "可用时间",
}
KNOWN_CONDITION_KEYS = frozenset(
    (*SERVINGS_KEYS, *MEAL_KEYS, *EXCLUDE_KEYS, *CONDITION_LABELS)
)

ENV_BASE_URL = "DEEPSEEK_BASE_URL"
ENV_MODEL = "DEEPSEEK_MODEL"
ENV_API_KEY = "DEEPSEEK_API_KEY"
ENV_TIMEOUT = "DEEPSEEK_TIMEOUT"
ENV_MCP_ENDPOINT = "AGENTFRIDGE_MCP_ENDPOINT"
ENV_MCP_TOKEN = "AGENTFRIDGE_MCP_TOKEN"
ENV_MCP_PROTOCOL = "AGENTFRIDGE_MCP_PROTOCOL_VERSION"
ENV_MCP_TIMEOUT = "AGENTFRIDGE_MCP_TIMEOUT"
ENV_TOOL_STATE_DIR = "AGENTFRIDGE_TOOL_STATE_DIR"
ENV_SEARCH_URL = ("AGENTFRIDGE_RECIPE_SEARCH_URL", "AGENTFRIDGE_RAG_URL")
ENV_SEARCH_TOKEN = ("AGENTFRIDGE_RECIPE_SEARCH_TOKEN", "RAG_API_TOKEN")
ENV_SEARCH_MIN_RELEVANCE = "AGENTFRIDGE_RECIPE_MIN_RELEVANCE"

PLAN_SCHEMA_HINT = """{
  "options": [
    {
      "recipe_id": "必须逐字取自候选列表",
      "title": "菜名",
      "mode": "new 或 remix 或 reheat",
      "reason": "可行性与排序理由",
      "ingredients": [{"name": "食材", "amount": "200克 或 2个 或 null"}],
      "steps": ["步骤"],
      "missing_ingredients": [{"name": "家里没有、需要补的食材", "amount": null}]
    }
  ],
  "recommended_recipe_id": "options 里的一个 recipe_id，可为 null",
  "gap": "没有可行方案时说明缺口，否则为 null"
}"""


class ModelIngredient(DTO):
    """模型输出的食材/缺料条目；用量保留自由文本，无法换算时按未知处理。"""

    name: Name
    amount: str | None = Field(default=None, max_length=64)


class ModelOption(DTO):
    recipe_id: str = Field(min_length=1, max_length=64)
    title: Name | None = None
    mode: Literal["reheat", "remix", "new"] = "new"
    reason: str | None = Field(default=None, max_length=500)
    ingredients: list[ModelIngredient] = Field(min_length=1, max_length=100)
    steps: list[Text] = Field(min_length=1, max_length=50)
    missing_ingredients: list[ModelIngredient] = Field(default_factory=list, max_length=50)


class ModelPlan(DTO):
    """一次规划只能二选一：候选内的可行方案，或明确的缺口说明。"""

    options: list[ModelOption] = Field(default_factory=list, max_length=10)
    recommended_recipe_id: str | None = Field(default=None, max_length=64)
    gap: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def outcome(self):
        if self.options and self.gap:
            raise ValueError("有可行方案时不能再给缺口说明")
        if not self.options and not (self.gap and self.gap.strip()):
            raise ValueError("必须给出候选内的可行方案或说明缺口")
        return self


def _scalar_text(value) -> str:
    """把契约里的 JsonValue 渲染成中文文本；无法表达的结构返回空串。"""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float, str)):
        return str(value).strip()
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return "、".join(text for text in (_scalar_text(item) for item in value) if text)
    return ""


def _servings(conditions: Mapping[str, object]) -> int | None:
    for key in SERVINGS_KEYS:
        if key not in conditions:
            continue
        value = conditions[key]
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and 1 <= value <= 99:
            return value
        match = re.fullmatch(r"([1-9][0-9]?)人?", _scalar_text(value))
        if match:
            return int(match.group(1))
    return None


def _meal_time(conditions: Mapping[str, object]) -> str | None:
    for key in MEAL_KEYS:
        text = _scalar_text(conditions.get(key))
        if text:
            return text[:32]
    return None


def _excluded(conditions: Mapping[str, object], context: ContextResult) -> list[str] | None:
    """明确忌口。返回 [] 表示“确认无忌口”，返回 None 表示尚未确认。"""
    for key in EXCLUDE_KEYS:
        if key not in conditions:
            continue
        value = conditions[key]
        if isinstance(value, str):
            return [item for item in re.split(r"[、,，;；/\s]+", value.strip()) if item]
        if isinstance(value, list):
            return [text for text in (_scalar_text(item) for item in value) if text]
    explicit = context.profile.explicit
    if explicit is not None and explicit.excluded_foods is not None:
        return list(explicit.excluded_foods)
    # 画像里没有登记忌口时按"无明确忌口"处理：补答轮通常只回人数和餐次，
    # 为一个不存在的画像字段反复追问会让人没法点菜；回复里会写明画像为空。
    return []


def check_requirements(value: MealInput, context: ContextResult) -> PlanningResult | None:
    """影响可用性的关键缺项先补问；其余条件缺失不阻塞规划。"""
    missing: list[Name] = []
    questions: list[str] = []
    if _servings(value.conditions) is None:
        missing.append("servings")
        questions.append("这次几个人吃？")
    if _meal_time(value.conditions) is None:
        missing.append("meal_time")
        questions.append("是哪一餐（早餐、午餐还是晚餐）？")
    if _excluded(value.conditions, context) is None:
        missing.append("excluded_foods")
        questions.append("有需要避开的食材或忌口吗？")
    if not missing:
        return None
    return PlanningResult(reply="；".join(questions), missing_fields=missing)


def _condition_text(value: MealInput, context: ContextResult) -> str:
    items: list[str] = []
    servings = _servings(value.conditions)
    if servings is not None:
        items.append(f"{servings}人份")
    meal = _meal_time(value.conditions)
    if meal:
        items.append(meal)
    excluded = _excluded(value.conditions, context)
    if excluded is not None:
        items.append("忌口：" + ("、".join(excluded) if excluded else "无"))
    for key, label in CONDITION_LABELS.items():
        text = _scalar_text(value.conditions.get(key))
        if text:
            items.append(f"{label}：{text}")
    for key, raw in value.conditions.items():
        if key in KNOWN_CONDITION_KEYS:
            continue
        text = _scalar_text(raw)
        if text:
            items.append(f"{key}：{text}")
    turns = [str(turn).strip() for turn in value.user_turns if str(turn).strip()]
    if turns:
        items.append("用户补充：" + " / ".join(turns))
    return "当次条件：" + "，".join(items) if items else ""


def _profile_text(context: ContextResult) -> str:
    items: list[str] = []
    explicit = context.profile.explicit
    if explicit is not None:
        if explicit.excluded_foods:
            items.append("忌口 " + "、".join(explicit.excluded_foods))
        if explicit.preferences:
            items.append("偏好 " + "、".join(explicit.preferences))
        if explicit.energy_kcal_target:
            items.append(f"能量目标 {explicit.energy_kcal_target} 千卡")
        if explicit.protein_g_target:
            items.append(f"蛋白质目标 {explicit.protein_g_target} 克")
    for update in context.profile.inferred[:20]:
        items.append(f"{update.key}={update.value}")
    return "家庭画像：" + "；".join(items) if items else ""


def _inventory_text(context: ContextResult) -> str:
    lots: list[str] = []
    for lot in context.inventory[:MAX_STOCK_ITEMS]:
        amount = f" {lot.quantity}{lot.unit or ''}" if lot.quantity else ""
        lots.append(f"{lot.name}{amount}")
    return "现有库存：" + "、".join(lots) if lots else "现有库存：无"


def _clamp(text: str, limit: int = MAX_QUERY_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip()


def build_query(value: MealInput, context: ContextResult) -> str:
    """检索查询只放「主食材 + 菜系/做法/口味」，不堆人数、餐次、忌口与画像。

    检索卡片的匹配对短语敏感：把人数、餐次、忌口、画像和整仓库存拼成一长句，实测会把
    relevance 压到 0.15 一线并触发闸门，而「土豆 番茄 家常菜」这类短语能到 0.44。
    条件与画像仍然完整进入规划提示词，只是不参与向量检索。
    """
    ingredients = [lot.name for lot in context.inventory[:2] if lot.name]
    keywords = [
        text
        for text in (
            _scalar_text(value.conditions.get("cuisine")),
            _scalar_text(value.conditions.get("cooking_method")),
            _scalar_text(value.conditions.get("preference")),
        )
        if text
    ]
    parts = [" ".join(ingredients)] if ingredients else []
    parts.append(" ".join(item[:16] for item in keywords) if keywords else "家常菜")
    query = " ".join(part for part in parts if part).strip()
    return _clamp(query or value.request.query.strip())


# 家里常备、不放进冰箱的调味料。它们不进库存清单，因此不算缺料——否则"要不要买酱油"
# 会把真正缺的主料淹掉，还会把缺 7 样的菜判成"差一点就能做"。
SEASONINGS = frozenset(
    {
        "盐", "食盐", "精盐", "细盐", "海盐",
        "糖", "白糖", "白砂糖", "绵白糖", "红糖", "冰糖",
        "油", "食用油", "植物油", "花生油", "菜籽油", "大豆油", "玉米油", "葵花籽油",
        "橄榄油", "色拉油", "调和油", "香油", "芝麻油", "花椒油", "红油", "辣椒油", "猪油",
        "酱油", "生抽", "老抽", "味极鲜", "蒸鱼豉油", "蚝油",
        "醋", "陈醋", "香醋", "白醋", "米醋",
        "料酒", "黄酒", "米酒", "花雕酒",
        "淀粉", "生粉", "玉米淀粉", "土豆淀粉", "红薯淀粉",
        "胡椒粉", "白胡椒粉", "黑胡椒粉", "花椒", "花椒粉", "八角", "桂皮", "香叶",
        "干辣椒", "辣椒面", "辣椒粉", "孜然", "孜然粉", "五香粉", "十三香", "咖喱粉",
        "味精", "鸡精", "鸡粉",
        "芝麻", "白芝麻", "黑芝麻", "熟芝麻", "小苏打", "泡打粉",
        "番茄酱", "豆瓣酱", "甜面酱", "黄豆酱", "海鲜酱", "沙茶酱", "叉烧酱", "芝麻酱",
        "腐乳", "豆豉", "蒜蓉辣酱",
    }
)
# 黄油、奶油要冷藏，属于真材料，不能按"油"字收尾的规则一起放过。
NON_SEASONING_FATS = frozenset({"黄油", "奶油"})
SEASONING_SUFFIXES = ("油", "盐", "糖")
# 清水也不算缺料：自来水不是要去买的东西。
WATER = frozenset({"水", "清水", "温水", "热水", "凉水", "冰水", "开水", "纯净水", "矿泉水"})


def _is_staple(name: str) -> bool:
    if name in WATER:
        return True
    if name in SEASONINGS:
        return True
    if name in NON_SEASONING_FATS:
        return False
    return len(name) > 1 and name.endswith(SEASONING_SUFFIXES)


def _missing_materials(context: ContextResult, item) -> list[str]:
    """候选里家里没有的主辅料。`ingredients` 只能引用库存批次，因此其余材料
    （含调味料，清水除外）都要进补购清单，与业务规则 T04 保持一致。"""
    stock = {lot.name.strip() for lot in context.inventory if lot.name}
    materials = item.recipe.get("materials")
    if not isinstance(materials, list):
        return []
    missing: list[str] = []
    for material in materials:
        name = material.get("name") if isinstance(material, dict) else None
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        if name in WATER:
            continue
        if name in stock:
            continue
        missing.append(name)
    return missing


def _candidate_payload(item, context: ContextResult) -> dict:
    """只把模型需要的字段送进提示词，步骤与用料各自截断，并带上缺料清单。"""
    recipe = item.recipe
    materials = recipe.get("materials")
    steps = recipe.get("step")
    missing = _missing_materials(context, item)
    return {
        "recipe_id": item.recipe_id,
        "name": recipe.get("name"),
        "cuisine": recipe.get("cuisine"),
        "preference": recipe.get("preference"),
        "materials": materials[:MAX_CANDIDATE_MATERIALS] if isinstance(materials, list) else materials,
        "steps": steps[:MAX_CANDIDATE_STEPS] if isinstance(steps, list) else steps,
        "missing": missing,
        # 主料缺口才决定「做不做得了」；油盐糖等常备调味料只影响是否要补购。
        "missing_main": [name for name in missing if not _is_staple(name)],
        "score": item.score,
    }


def build_prompt(value: MealInput, context: ContextResult, candidates: RecipeSearchData) -> str:
    rules = "\n".join(
        [
            "你是智能冰箱的菜谱规划环节，只做候选菜谱内部的可行性与排序。",
            "硬规则：",
            "1. 只能选择下面候选列表里的 recipe_id，禁止编造候选之外的菜谱或 recipe_id。",
            "2. 先按现有库存、忌口、人数、餐次和可用时间判断可行性，再给出排序。",
            "3. 每个候选都带了 missing（家里没有的全部主辅料，清水除外）与 missing_main"
            "（其中真正的主料缺口）。是否做得了只看 missing_main：超过 3 项不要推荐；"
            "油盐糖等常备调味料只影响补购清单，不要把只缺调味料的菜判成做不了。",
            "4. 推荐里的 missing_ingredients 必须与候选的 missing 一致，不能自己加家里没有的食材，"
            "也不要把调味料或清水列进去。",
            "5. 所有候选缺料都超过 3 项时，options 留空数组，在 gap 里直接说要补哪几样。",
            "6. 只输出一个 JSON 对象，不要输出 JSON 以外的任何文字或代码块。",
            STRUCTURED_DISCIPLINE,
            "7. 不写「请业务校验」「待复核」「请用户确认」之类的流程话术，也不复述规则。",
            "",
            "输出结构：",
            PLAN_SCHEMA_HINT,
            "",
            _condition_text(value, context) or "当次条件：未明确",
            _profile_text(context) or "家庭画像：无",
            _inventory_text(context),
            "",
            "候选菜谱（recipe_id 必须逐字取自这里）：",
            json.dumps(
                [
                    _candidate_payload(item, context)
                    for item in candidates.items[:MAX_PROMPT_CANDIDATES]
                ],
                ensure_ascii=False,
            ),
        ]
    )
    return _clamp(rules, MAX_PROMPT_CHARS)


def _json_object(content: str) -> dict:
    """严格解析模型输出：允许去掉代码块围栏，但围栏内必须是单个 JSON 对象。"""
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("菜谱规划模型输出不是有效 JSON") from exc
    if not isinstance(raw, dict):
        raise ValueError("菜谱规划模型输出必须是单个 JSON 对象")
    return raw


def _measure(amount: str | None) -> tuple[str | None, str | None]:
    """把“200克/2个”拆成契约要求的数值与单位；无法可靠换算时保留未知。"""
    if amount is None:
        return None, None
    match = re.fullmatch(r"([0-9]{1,14}(?:\.[0-9]{1,4})?)\s*(\S{1,32})", str(amount).strip())
    if not match:
        return None, None
    try:
        if Decimal(match.group(1)) <= 0:
            return None, None
    except InvalidOperation:
        return None, None
    return match.group(1), match.group(2)


def _ingredient(item: ModelIngredient) -> Ingredient:
    quantity, unit = _measure(item.amount)
    return Ingredient(name=item.name, quantity=quantity, unit=unit)


# 同一物理量的单位换算（只做确定换算，不能换算就保留未知）。
_UNIT_GROUPS = {
    "g": ("g", "克"),
    "kg": ("kg", "千克"),
    "ml": ("ml", "毫升"),
    "l": ("l", "升"),
}


def _in_lot_unit(amount: str | None, lot_unit: str | None) -> tuple[str | None, str | None]:
    """把配方用量换算成库存批次的单位；换算不了就返回未知，不猜。"""
    quantity, unit = _measure(amount)
    if quantity is None or unit is None or not lot_unit:
        return None, None
    if unit == lot_unit:
        return quantity, lot_unit
    group_of = {alias: base for base, aliases in _UNIT_GROUPS.items() for alias in aliases}
    base, target = group_of.get(unit), group_of.get(lot_unit)
    if base is None or target is None or base == target:
        return None, None
    try:
        value = Decimal(quantity)
    except InvalidOperation:
        return None, None
    scale = {("g", "kg"): Decimal(1000), ("kg", "g"): Decimal("0.001"),
             ("ml", "l"): Decimal(1000), ("l", "ml"): Decimal("0.001")}.get((base, target))
    if scale is None:
        return None, None
    return format(value / scale, "f"), lot_unit


def _stock_split(candidate, context: ContextResult) -> tuple[list[Ingredient], list[Ingredient]]:
    """按候选配方的真实用料拆分「用家里库存」与「需要补购」。

    业务校验（T04 `check_recipe_option`）要求 `ingredients` 只能引用本轮库存里的
    批次名称与单位，其余主辅料必须进补购清单；因此以候选配方为准逐项分配，
    不用模型编的用量覆盖真实库存单位。
    """
    lots = {lot.name.strip(): lot for lot in context.inventory if lot.name}
    ingredients: list[Ingredient] = []
    additional: list[Ingredient] = []
    recipe = candidate.recipe if isinstance(candidate.recipe, dict) else {}
    for material in recipe.get("materials") or []:
        name = material.get("name") if isinstance(material, dict) else None
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        if name in WATER:
            continue
        lot = lots.get(name)
        if lot is not None:
            quantity, unit = _in_lot_unit(material.get("amount"), lot.unit)
            ingredients.append(
                Ingredient(lot_id=lot.lot_id, name=lot.name, quantity=quantity, unit=unit)
            )
            continue
        quantity, unit = _measure(material.get("amount"))
        additional.append(Ingredient(name=name, quantity=quantity, unit=unit))
    return ingredients, additional


def _sources(context: ContextResult):
    """提案来源沿用 T01 授权证据；同一来源只保留一条。"""
    seen, sources = set(), []
    for source in context.evidence:
        if source.source_ref in seen:
            continue
        seen.add(source.source_ref)
        sources.append(source)
    return sources


def _title(option: ModelOption, candidate) -> Name:
    fallback = candidate.recipe.get("name")
    text = (option.title or "").strip() or (fallback.strip() if isinstance(fallback, str) else "")
    return text[:255].strip() or f"候选{option.recipe_id[:16]}"


def _reply(options: list[MealOption], recommended: str | None, reasons: dict[str, str]) -> str:
    top = next((option for option in options if option.option_id == recommended), options[0])
    missing = [item.name for item in top.additional_ingredients]
    parts = [f"推荐「{top.title}」"]
    # 模型给的理由常常自带句号，拼进括号会出现"（…。）。"这种双层标点。
    reason = (reasons.get(top.option_id) or "").strip().rstrip("。；;")
    parts.append(f"（{reason}）。" if reason else "。")
    parts.append("缺料：" + "、".join(missing) + "。" if missing else "现有食材基本够用。")
    others = [option.title for option in options if option.option_id != top.option_id]
    if others:
        parts.append("备选：" + "、".join(f"「{title}」" for title in others) + "。")
    return _clamp("".join(parts))


def _log_plan_failure(content: str, exc: Exception) -> None:
    """模型输出不合规时把原文落盘：平台侧只回 MEAL_PLANNING_FAILED，看不到正文。"""
    path = os.environ.get("AGENTFRIDGE_MEAL_DEBUG_LOG", "/tmp/meal-plan-errors.log")
    try:
        with open(path, "a", encoding="utf-8") as log:
            log.write(content[:6000] + "\n--- validation ---\n" + str(exc)[:2000] + "\n\n")
    except OSError:
        pass


def _plan_with_retry(chat, value, context, candidates):
    """模型输出无效时重试一次：deepseek-flash 偶发把 token 花在推理上、正文为空。"""
    last: Exception | None = None
    for attempt in (1, 2):
        try:
            content = chat(build_prompt(value, context, candidates))
        except AgentFailure as exc:
            _log_plan_failure(f"attempt={attempt} {exc.detail.code}", exc)
            last = exc
            continue
        try:
            return ModelPlan.model_validate(_json_object(content))
        except ValidationError as exc:
            _log_plan_failure(f"attempt={attempt}\n{content}", exc)
            last = exc
    raise ValueError("菜谱规划模型输出不符合约定结构") from last


def plan_meal(
    chat: Chat,
    value: MealInput,
    context: ContextResult,
    candidates: RecipeSearchData,
) -> PlanningResult:
    """真实模型在候选内做可行性与排序，产出带选项的菜谱草稿。"""
    versions = context.versions
    if versions.inventory_version is None or versions.profile_version is None:
        return PlanningResult(reply="本轮上下文缺少库存或画像版本，暂不能生成菜谱草稿，请稍后重试。")

    plan = _plan_with_retry(chat, value, context, candidates)

    index = {}
    for item in candidates.items:
        index.setdefault(item.recipe_id, item)

    options: list[MealOption] = []
    reasons: dict[str, str] = {}
    for option in plan.options:
        candidate = index.get(option.recipe_id)
        if candidate is None:
            raise ValueError(f"模型引用了本次候选之外的 recipe_id：{option.recipe_id}")
        if any(existing.option_id == option.recipe_id for existing in options):
            raise ValueError(f"模型重复引用同一候选：{option.recipe_id}")
        ingredients, additional = _stock_split(candidate, context)
        options.append(
            MealOption(
                option_id=option.recipe_id,
                mode=option.mode,
                title=_title(option, candidate),
                ingredients=ingredients,
                steps=option.steps,
                additional_ingredients=additional,
            )
        )
        if option.reason:
            reasons[option.recipe_id] = option.reason.strip()

    if not options:
        gap = (plan.gap or "").strip()
        # 只保留一句结论：模型已经说了"没有可行方案"就不再重复前缀。
        if gap.startswith("没有可行方案") or gap.startswith("当前没有可行方案"):
            return PlanningResult(reply=_clamp(gap))
        return PlanningResult(reply=_clamp("没有可行方案：" + gap if gap else "没有可行方案，需要先补主料。"))

    recommended = plan.recommended_recipe_id
    if recommended is None:
        recommended = options[0].option_id
    elif recommended not in {option.option_id for option in options}:
        raise ValueError("模型给出的推荐项不在本次可选方案内")

    proposal = ProposalCreate(
        kind="meal",
        payload=MealPayload(options=options, recommended_option_id=recommended),
        sources=_sources(context),
        expected_versions=versions,
    )
    return PlanningResult(reply=_reply(options, recommended, reasons), proposal=proposal)


def meal_handler(
    value: MealInput,
    context: ContextResult,
    candidates: RecipeSearchData,
    *,
    chat: Chat | None = None,
) -> PlanningResult:
    """图内节点入口；`chat` 只供测试注入替身，正式装配用环境变量构造。"""
    try:
        return plan_meal(chat or default_chat(), value, context, candidates)
    except Exception as exc:
        # 平台只回 MEAL_PLANNING_FAILED，异常正文必须自己落盘才能定位。
        _log_plan_failure(repr(exc), exc)
        raise


def _secret(value) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else str(value)


def _completion_text(response: httpx.Response) -> str:
    """解析 OpenAI 兼容响应。只校验结构完整与模型名非空。

    DeepSeek 会把请求别名映射成别的 `model` 值（例如 `deepseek-chat` 返回
    `deepseek-flash`），因此不做返回模型与请求模型的严格相等校验。
    """
    if response.status_code >= 400:
        codes = {
            400: ("INVALID_MODEL_REQUEST", "模型参数不受支持或请求无效"),
            401: ("AUTH_FAILED", "模型认证无效或已过期"),
            402: ("QUOTA_EXCEEDED", "账号余额不足"),
            403: ("ACCESS_DENIED", "账号无权调用该模型"),
            404: ("MODEL_NOT_AVAILABLE", "模型名或接口路径不存在"),
            422: ("INVALID_MODEL_REQUEST", "模型请求参数不符合接口规范"),
            429: ("RATE_LIMITED", "调用限流或账号配额不足"),
        }
        code, message = codes.get(
            response.status_code, ("MODEL_HTTP_ERROR", f"模型接口返回 HTTP {response.status_code}")
        )
        raise AgentFailure(code, message)
    try:
        body = response.json()
    except ValueError as exc:
        raise AgentFailure("MODEL_API_ERROR", "模型接口响应不是有效 JSON") from exc
    try:
        if not isinstance(body, dict) or body.get("error"):
            raise ValueError("响应不是正常的对话完成对象")
        content = body["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("模型回复为空")
        model = body.get("model")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("返回缺少模型名")
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        # 平台只回一个笼统错误，正文落盘才能判断是上游报错还是回复被截断。
        _log_plan_failure(response.text[:2000], exc)
        raise AgentFailure("INVALID_PROVIDER_RESPONSE", "模型未返回有效的对话完成响应") from exc
    return content


class DeepSeekChat:
    """DeepSeek 的 OpenAI 兼容对话调用：提示词进、纯文本出。密钥只在请求头里。"""

    def __init__(
        self,
        base_url: str,
        api_key: str | SecretStr,
        *,
        model: str = DEFAULT_MODEL,
        client: httpx.Client | None = None,
        timeout: float = 120.0,
    ):
        if not base_url.strip() or not str(base_url).startswith(("http://", "https://")):
            raise ValueError("DEEPSEEK_BASE_URL 必须是以 http(s):// 开头的地址")
        self.endpoint = base_url.rstrip("/") + CHAT_PATH
        self.api_key, self.model, self.timeout = api_key, model, timeout
        self._client = client

    def __call__(self, prompt: str) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "temperature": 0.1,
            "max_tokens": 8000,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {_secret(self.api_key)}",
            "Content-Type": "application/json",
        }
        client = self._client or httpx.Client(timeout=self.timeout)
        with observability.model_span(self.model, "deepseek") as span:
            try:
                response = client.post(self.endpoint, json=body, headers=headers, timeout=self.timeout)
            except httpx.TimeoutException as exc:
                raise AgentFailure("MODEL_TIMEOUT", "菜谱规划模型调用超时") from exc
            except httpx.HTTPError as exc:
                raise AgentFailure("MODEL_HTTP_ERROR", "菜谱规划模型网络连接失败") from exc
            finally:
                if self._client is None:
                    client.close()
            content = _completion_text(response)
            if span is not None:
                try:
                    observability.record_usage(
                        span, model=self.model, system="deepseek", usage=response.json().get("usage") or {}
                    )
                except ValueError:
                    pass
            return content


def _env_text(env: Mapping[str, str], names: tuple[str, ...], *, required: bool = False) -> str | None:
    for name in names:
        value = env.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    if required:
        raise RuntimeError(
            "缺少必需环境变量：" + " 或 ".join(names) + "（部署配置见 apps/agents/README.md）"
        )
    return None


def _env_number(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _env_text(env, (name,))
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} 必须是数字，收到 {raw!r}") from exc
    if value <= 0:
        raise RuntimeError(f"{name} 必须大于 0")
    return value


def build_chat(environ: Mapping[str, str] | None = None, *, client: httpx.Client | None = None) -> Chat:
    """按环境变量构造 DeepSeek 对话调用；密钥不落代码。"""
    from fridge_agents.deploy.model_connections import remote_chat
    configured = remote_chat(DeepSeekChat) if environ is None else None
    if configured is not None:
        return configured
    env = os.environ if environ is None else environ
    return DeepSeekChat(
        _env_text(env, (ENV_BASE_URL,)) or DEFAULT_BASE_URL,
        _env_text(env, (ENV_API_KEY,), required=True),
        model=_env_text(env, (ENV_MODEL,)) or DEFAULT_MODEL,
        client=client,
        timeout=_env_number(env, ENV_TIMEOUT, 120.0),
    )


@cache
def default_chat() -> Chat:
    return build_chat()


def _context_reader(env: Mapping[str, str]) -> Callable[[MealInput], ScopedRead]:
    """T01 授权上下文读取；每轮新建执行器，登记按请求与上下文隔离。"""
    directory = Path(_env_text(env, (ENV_TOOL_STATE_DIR,), required=True))
    endpoint = _env_text(env, (ENV_MCP_ENDPOINT,), required=True)
    token = SecretStr(_env_text(env, (ENV_MCP_TOKEN,), required=True))
    protocol = _env_text(env, (ENV_MCP_PROTOCOL,), required=True)
    timeout = _env_number(env, ENV_MCP_TIMEOUT, 120.0)

    def read_context(value: MealInput) -> ScopedRead:
        executor = ToolExecutor(
            directory,
            value.request.request_id,
            value.request.context_id,
            transport=StreamableMCPClient(
                endpoint, token, protocol_version=protocol, timeout=timeout
            ),
            request_id_from_grant=True,
        )
        return executor.read_context(value)

    return read_context


def _recipe_searcher(env: Mapping[str, str]) -> Callable[[MealInput, str], ScopedRead]:
    min_relevance = _env_text(env, (ENV_SEARCH_MIN_RELEVANCE,))
    client = RecipeSearchClient(
        _env_text(env, ENV_SEARCH_URL, required=True),
        SecretStr(_env_text(env, ENV_SEARCH_TOKEN, required=True)),
        min_relevance=float(min_relevance) if min_relevance is not None else None,
    )
    return client.search


def build_meal_services(
    *,
    read_context: Callable[[MealInput], ScopedRead] | None = None,
    search: Callable[[MealInput, str], ScopedRead] | None = None,
    chat: Chat | None = None,
    environ: Mapping[str, str] | None = None,
) -> MealServices:
    """装配 ④ 的 `MealServices`；零参数调用即由环境变量注入真实 T01、检索与模型。"""
    env = os.environ if environ is None else environ
    return MealServices(
        read_context=read_context or _context_reader(env),
        search=search or _recipe_searcher(env),
        build_query=build_query,
        meal_handler=partial(meal_handler, chat=chat or build_chat(env)),
        check_requirements=check_requirements,
        context_from_grant=True,
    )
