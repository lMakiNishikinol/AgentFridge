"""④：可信条件下的候选过滤、批次分配及软排序；复用 A 的读取编排。"""

import re
from datetime import UTC, datetime
from decimal import Decimal

from fridge_bridge.business import (
    Ingredient,
    MealOption,
    MealPayload,
    ProposalCreate,
    SourceRef,
)
from fridge_bridge.contracts import DTO, ErrorBody
from pydantic import AwareDatetime, Field, HttpUrl

from fridge_agents.orchestration.meal import MealInput, RecipeSearchData
from fridge_agents.orchestration.tools import PlanningResult
from fridge_agents.planning.meal_evidence import leftover_issues
from fridge_agents.planning.models import (
    MealConditions,
    RankingPolicy,
    RecipeContent,
)
from fridge_agents.planning.skills import load_skill

def _is_seasoning(name: str) -> bool:
    """调味品按包含匹配：食用油/食油/花生油/菜籽油都算常备。"""
    return any(
        term in name or name in term
        for term in ("盐", "油", "生抽", "老抽", "糖", "醋", "料酒", "淀粉",
                     "胡椒", "蚝油", "香油", "鸡精", "味精")
    )


# 常备调味品：家里默认有，不作为缺料硬拦，否则任何菜谱都“缺盐”。
_SEASONING = frozenset(
    {
        "盐",
        "食盐",
        "食用油",
        "油",
        "生抽",
        "老抽",
        "糖",
        "白糖",
        "醋",
        "料酒",
        "淀粉",
        "胡椒粉",
        "蚝油",
        "香油",
        "鸡精",
        "味精",
    }
)

# 菜谱步骤里会直接点名的器具；没有结构化事实时用它们做粗筛，避免推荐用户做不了的做法。
_STEP_EQUIPMENT = (
    "高压锅",
    "压力煲",
    "电压力锅",
    "空气炸锅",
    "烤箱",
    "微波炉",
    "蒸锅",
    "炒锅",
    "平底锅",
    "汤锅",
    "砂锅",
    "电饭煲",
    "破壁机",
    "料理机",
)


class RecipeSource(DTO):
    site: str
    url: HttpUrl
    fetched_at: AwareDatetime
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


def failure(code, message):
    return PlanningResult(error=ErrorBody(code=code, message=message))


def ask(fields, text):
    return PlanningResult(reply=text, missing_fields=sorted(set(fields))[:30])


def parse_amount(raw):
    """仅接受完整的明确量，不解析‘约’、范围、适量或括号中的补充。"""
    match = re.fullmatch(
        r"\s*(\d+(?:\.\d{1,4})?)\s*(g|克|kg|千克|ml|毫升|l|升|个|只|颗|枚|片|包)\s*",
        raw or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    quantity, unit = Decimal(match[1]), match[2].lower()
    unit, factor = {
        "克": ("g", 1),
        "kg": ("g", 1000),
        "千克": ("g", 1000),
        "毫升": ("ml", 1),
        "l": ("ml", 1000),
        "升": ("ml", 1000),
    }.get(unit, (unit, 1))
    if quantity <= 0:
        return None
    return quantity * factor, unit


def amount_text(quantity):
    value = format(quantity, "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


class MealPlanner:
    def __init__(self, *, policy=None, clock=lambda: datetime.now(UTC)):
        self.policy = policy or RankingPolicy()
        self.clock = clock
        self.instruction = load_skill("meal-draft")

    @staticmethod
    def conditions(value: MealInput):
        # 不消费 conditions 中别的路由字段；自己的命名空间严格校验。
        return MealConditions.model_validate(value.conditions.get("c_planning", {}))

    def check_requirements(self, value, context):
        try:
            if context.context_id != value.request.context_id:
                return failure("CONTEXT_MISMATCH", "上下文与当前请求不匹配")
            if value.request.execution_not_after <= self.clock():
                return failure("EXECUTION_EXPIRED", "用餐规划请求已过期")
            lot_ids = [lot.lot_id for lot in context.inventory]
            if len(lot_ids) != len(set(lot_ids)):
                return failure("DUPLICATE_LOT", "库存快照包含重复批次")
            conditions = self.conditions(value)
            available_ids = {
                lot.lot_id
                for lot in context.inventory
                if lot.category != "unknown"
                and (lot.expires_at is None or lot.expires_at > self.clock())
            }
            if set(conditions.required_lot_ids) - available_ids:
                return failure(
                    "REQUIRED_LOT_UNAVAILABLE", "指定批次不存在、不可用或已过期"
                )
            if any(
                item not in context.profile.inferred
                for item in conditions.history.effective_inferences
            ):
                return failure("INFERENCE_SCOPE_MISMATCH", "有效推测不属于当前授权画像")
        except (ValueError, TypeError):
            return failure("MEAL_CONDITIONS_INVALID", "用餐条件不合法")
        missing = list(context.missing_fields)
        if conditions.people is None:
            missing.append("people")
        if conditions.available_equipment is None:
            missing.append("available_equipment")
        if (
            context.versions.profile_version is None
            or context.versions.inventory_version is None
        ):
            return failure("VERSIONS_REQUIRED", "库存和画像必须有可信版本")
        if missing:
            return ask(missing, "请补充本次人数、可用厨具或上下文列出的必要信息。")
        return None

    def build_query(self, value, context):
        conditions = self.conditions(value)
        dishes = "、".join(dict.fromkeys(conditions.dishes))
        names = "、".join(dict.fromkeys(lot.name for lot in context.inventory))
        parts = []
        if dishes:
            # 点名菜是本轮检索目标，放在最前且不再埋进长对话。
            parts.append(f"目标菜名：{dishes}")
        else:
            parts.append(value.request.query[:1200])
        parts.extend(
            [f"已有食材：{names[:500]}", f"{conditions.people or '待确认'}人"]
        )
        from fridge_agents.orchestration.meal import RetrievalPlan

        return RetrievalPlan(mode="parallel", query="；".join(parts)).query

    @staticmethod
    def retrieval(value):
        # 缺省用依赖式，避免先让模型猜库存或家庭设置。
        from fridge_agents.orchestration.meal import RetrievalPlan

        return RetrievalPlan(mode="dependent")

    @staticmethod
    def _inventory_index(context):
        """每轮只排序、解析库存一次；索引不跨请求缓存。"""
        by_name, amounts = {}, {}
        for lot in sorted(
            context.inventory,
            key=lambda lot: lot.expires_at or datetime.max.replace(tzinfo=UTC),
        ):
            by_name.setdefault(lot.name, []).append(lot)
            amounts[lot.lot_id] = (
                parse_amount(f"{lot.quantity} {lot.unit}")
                if lot.quantity is not None
                else None
            )
        return by_name, amounts

    def _allocate(self, recipe, conditions, now, inventory_index):
        ingredients, shopping, missing = [], [], []
        remaining = {}
        by_name, amounts = inventory_index
        for material in recipe.materials:
            if _is_seasoning(material.name):
                # 常备调味品不算缺料：列进食材但用量未知，不参与库存淘汰。
                ingredients.append(
                    Ingredient(name=material.name, quantity=None, unit=None)
                )
                continue
            lots = by_name.get(material.name, ())
            if not lots and len(material.name) >= 2:
                # 别名/包含匹配：“米饭”要能对上库存里的“剩米饭”。
                lots = tuple(
                    lot
                    for key, items in by_name.items()
                    if material.name in key or key in material.name
                    for lot in items
                )
            if material.name in conditions.pantry and not lots:
                measured = parse_amount(material.amount)
                ingredients.append(
                    Ingredient(
                        name=material.name,
                        quantity=amount_text(measured[0]) if measured else None,
                        unit=measured[1] if measured else None,
                    )
                )
                continue
            measured = parse_amount(material.amount)
            if measured is None:
                # 用量没写成数字时不阻断候选：有对应批次就只标未知用量，
                # 没有批次则按缺料处理（允许补购就进补购清单）。
                lot = next(
                    (
                        item
                        for item in lots
                        if item.name == material.name and item.category != "unknown"
                    ),
                    None,
                )
                if lot is not None:
                    ingredients.append(
                        Ingredient(
                            lot_id=lot.lot_id,
                            name=material.name,
                            quantity=None,
                            unit=None,
                        )
                    )
                elif conditions.allow_shopping:
                    shopping.append(
                        Ingredient(name=material.name, quantity=None, unit=None)
                    )
                else:
                    return None, [], []
                continue
            needed, unit = measured
            matched_unknown = False
            for lot in lots:
                if (
                    lot.name != material.name
                    or lot.category == "unknown"
                    or (lot.expires_at and lot.expires_at <= now)
                ):
                    continue
                available = amounts[lot.lot_id]
                if available is None or available[1] != unit:
                    matched_unknown = True
                    continue
                remaining.setdefault(lot.lot_id, available[0])
                used = min(needed, remaining[lot.lot_id])
                if used:
                    ingredients.append(
                        Ingredient(
                            lot_id=lot.lot_id,
                            name=lot.name,
                            quantity=amount_text(used),
                            unit=unit,
                        )
                    )
                    remaining[lot.lot_id] -= used
                    needed -= used
                if not needed:
                    break
            if needed:
                if matched_unknown:
                    missing.append("inventory_quantity:" + material.name)
                elif conditions.allow_shopping:
                    shopping.append(
                        Ingredient(
                            name=material.name, quantity=amount_text(needed), unit=unit
                        )
                    )
                else:
                    return None, [], []  # 确定缺料且不允许补购，此候选不可行。
        if not ingredients and shopping:
            # MealOption 要求 ingredients 非空；全补购不伪造成库存。
            return None, [], ["available_ingredients"]
        return ingredients, shopping, missing

    def __call__(self, value: MealInput, context, found: RecipeSearchData):
        needed = self.check_requirements(value, context)
        if needed is not None:
            return needed
        conditions, now = self.conditions(value), self.clock()
        explicit = context.profile.explicit
        excluded = set(conditions.excluded_foods) | set(
            explicit.excluded_foods or [] if explicit else []
        )
        preferences = set(conditions.preferences) | set(
            explicit.preferences or [] if explicit else []
        )
        feasible, missing = [], []
        seen = set()
        try:
            inventory_index = self._inventory_index(context)
            for candidate in found.items:
                if candidate.recipe_id in seen:
                    return failure("DUPLICATE_RECIPE", "检索返回重复菜谱标识")
                seen.add(candidate.recipe_id)
                recipe = RecipeContent.model_validate(candidate.recipe)
                # 保守匹配：限制词命中名称或任一原料时淘汰，历史不能放宽。
                if any(
                    term in name
                    for term in excluded
                    for name in [recipe.name, *(m.name for m in recipe.materials)]
                ):
                    continue
                facts = conditions.recipe_facts.get(candidate.recipe_id)
                # 结构化菜谱事实由检索侧提供；缺事实时按“未知”放行，交给规划模型
                # 读步骤判断，但步骤里点名的器具用户没有时仍要淘汰，避免推荐做不了的菜。
                if facts is None and conditions.available_equipment:
                    named = {
                        device
                        for device in _STEP_EQUIPMENT
                        if any(device in step for step in recipe.step)
                    }
                    if named - set(conditions.available_equipment):
                        continue
                if facts is not None:
                    if set(facts.required_equipment) - set(conditions.available_equipment):
                        continue
                    if (
                        conditions.max_minutes is not None
                        and facts.minutes > conditions.max_minutes
                    ):
                        continue
                    if facts.servings != conditions.people:
                        missing.append("portion_conversion:" + candidate.recipe_id)
                        continue
                ingredients, shopping, gaps = self._allocate(
                    recipe, conditions, now, inventory_index
                )
                missing.extend(gaps)
                if ingredients is None or gaps:
                    continue
                used = {
                    ingredient.lot_id for ingredient in ingredients if ingredient.lot_id
                }
                if set(conditions.required_lot_ids) - used:
                    continue
                leftover_problems = [
                    problem
                    for lot in context.inventory
                    if lot.lot_id in used and lot.category == "leftover"
                    for problem in leftover_issues(
                        lot,
                        conditions.leftover_evidence.get(lot.lot_id),
                        mode="new",
                        value=value,
                        context=context,
                        now=now,
                    )
                ]
                if leftover_problems:
                    missing.extend(
                        problem.code
                        for problem in leftover_problems
                        if problem.severity == "missing"
                    )
                    continue
                source = RecipeSource.model_validate(candidate.source)
                reference = SourceRef(
                    source_ref=candidate.recipe_id,
                    kind="knowledge",
                    title=recipe.name,
                    version=source.content_hash,
                    observed_at=source.fetched_at,
                )
                option = MealOption(
                    option_id=candidate.recipe_id,
                    mode="new",
                    title=recipe.name,
                    ingredients=ingredients,
                    additional_ingredients=shopping,
                    steps=recipe.step,
                    source_refs=[reference.source_ref],
                )
                used_ids = {item.lot_id for item in ingredients if item.lot_id}
                expires = [
                    lot.expires_at
                    for lot in context.inventory
                    if lot.lot_id in used_ids and lot.expires_at
                ]
                urgency = max(
                    (
                        max(0, 1 - (expiry - now).total_seconds() / (7 * 86400))
                        for expiry in expires
                    ),
                    default=0,
                )
                policy = self.policy
                days = len(set(conditions.history.effective_dates))
                progress = min(
                    1,
                    max(0, days - policy.history_days + 1) / policy.maturity_ramp_days,
                )
                weight = (
                    policy.immature_history_weight
                    + (policy.mature_history_weight - policy.immature_history_weight)
                    * progress
                )
                preference = any(
                    term in text
                    for term in preferences
                    for text in [recipe.name, *recipe.preference]
                )
                history = float(
                    candidate.recipe_id in conditions.history.preferred_recipe_ids
                    or any(
                        item.key in {"food_preference", "cooking_preference"}
                        and any(
                            item.value in text
                            for text in [
                                recipe.name,
                                *recipe.preference,
                                *(m.name for m in recipe.materials),
                            ]
                        )
                        for item in conditions.history.effective_inferences
                    )
                )
                recent = float(
                    candidate.recipe_id in conditions.history.recent_recipe_ids
                )
                # RAG 的重排顺序在同分时保留；不使用余弦 score 覆盖重排顺序。
                score = (
                    policy.expiry_weight * urgency
                    + policy.explicit_preference_weight * preference
                    + weight * history
                    - policy.diversity_weight * recent
                    # 事实缺失时用中性时长排序，只影响次序，不影响可行性判定。
                    + policy.time_weight / (facts.minutes if facts is not None else 30)
                )
                feasible.append(
                    (bool(shopping), not preference, -score, option, reference)
                )
        except (ValueError, TypeError, ArithmeticError):
            return failure("RECIPE_DATA_INVALID", "菜谱、来源或数量无法通过结构校验")
        if not feasible:
            if missing:
                return ask(
                    missing,
                    "请补充候选的份量、制作条件或库存数量；缺少可信信息时不生成可确认方案。",
                )
            return PlanningResult(
                reply="当前没有满足禁忌、库存、厨具和时间条件的方案，请补充食材或明确调整条件。"
            )
        feasible.sort(key=lambda row: (row[0], row[1], row[2]))
        selected = feasible[:10]
        proposal = ProposalCreate(
            kind="meal",
            payload=MealPayload(
                options=[row[3] for row in selected],
                recommended_option_id=selected[0][3].option_id,
            ),
            sources=[row[4] for row in selected],
            expected_versions=context.versions,
        )
        return PlanningResult(
            reply="已按本轮条件选出方案，做法保留原资料；补购项单列，营养未估算。",
            proposal=proposal,
        )
