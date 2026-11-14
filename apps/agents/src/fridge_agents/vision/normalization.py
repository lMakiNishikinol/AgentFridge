"""保守、可追溯的精确别名处理；不做相似食品合并或目录身份裁决。"""

from fridge_agents.vision.schemas import Food, NameNormalization, ObservedFood

NORMALIZATION_VERSION = "vision-alias-1"
ALIASES = {
    "西红柿": ("番茄", "tomato-zh-1"),
    "西红柿炒鸡蛋": ("番茄炒蛋", "tomato-egg-zh-1"),
    "番茄炒鸡蛋": ("番茄炒蛋", "tomato-egg-zh-1"),
    "西红柿炒蛋": ("番茄炒蛋", "tomato-egg-zh-1"),
}


def normalize_name(name: str, *, uncertain: bool = False) -> NameNormalization:
    target, rule = ALIASES.get(name, (name, None)) if not uncertain else (name, None)
    return NameNormalization(original=name, standard=target,
                             basis="uncertain" if uncertain else "exact_alias" if rule else "unchanged",
                             rule_id=rule, version=NORMALIZATION_VERSION)


def normalize_food(food: Food) -> ObservedFood:
    # 输出再次经过本函数时也保留第一次解析的模型名称。
    if isinstance(food, ObservedFood):
        return ObservedFood.model_validate(food.model_dump(warnings=False))
    identity = normalize_name(food.food_name, uncertain=food.status == "uncertain")
    ingredients = [normalize_name(name) for name in food.visible_ingredients]
    values = food.model_dump()
    values["food_name"] = identity.standard
    values["visible_ingredients"] = list(dict.fromkeys(item.standard for item in ingredients))
    return ObservedFood(**values, raw_model_name=food.food_name,
                        standard_name=identity.standard if food.status == "identified" else None,
                        normalization=identity, raw_visible_ingredients=list(food.visible_ingredients),
                        ingredient_normalizations=ingredients)
