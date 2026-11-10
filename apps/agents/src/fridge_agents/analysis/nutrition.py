"""②到唯一算术核心的显式映射，不把实际份量当成每100g资料。"""

from decimal import Decimal

from fridge_nutrition import ANALYSIS, Basis, Error, Item, Nutrient, Quantity, Result, Versions, calculate

from .schemas import Nutrients

FIELDS = {"carbohydrate_g": "carbs_g"}
UNITS = {"energy_kcal": "kcal", "protein_g": "g", "fat_g": "g",
         "carbs_g": "g", "fiber_g": "g", "sodium_mg": "mg"}


def calculate_portion(nutrients: dict, weight: str, *, item_ref: str, food_ref: str,
                      versions: Versions = ANALYSIS):
    mapped = {}
    for name, value in nutrients.items():
        target = FIELDS.get(name, name)
        if target in mapped:
            return Result("error", {key: None for key in UNITS}, dict(UNITS), versions,
                          error=Error("DUPLICATE_NUTRIENT_MAPPING", "nutrients"))
        # 未知字段交给核心明确拒绝；不能静默丢弃。
        mapped[target] = Nutrient(value, UNITS.get(target, "unsupported"))
    return calculate([Item(item_ref, food_ref, mapped, Basis("per_100g", "100", "g"),
                           Quantity(weight, "g"))], versions)


def legacy_values(value: Nutrients) -> dict:
    # 仅兼容旧的本地Decimal模型；冻结资料路径直接传原始字符串。
    return {key: None if number is None else format(number, "f")
            for key, number in value.model_dump().items()}


def to_analysis_values(values: dict) -> Nutrients:
    reverse = {value: key for key, value in FIELDS.items()}
    return Nutrients.model_validate({reverse.get(key, key): None if value is None else Decimal(value)
                                    for key, value in values.items()})
