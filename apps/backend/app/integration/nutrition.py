"""T06内部纯包装器；不查询资料、不写库存、不注册路由。"""
from dataclasses import dataclass

from pydantic import TypeAdapter
from fridge_bridge.business import Amount, NutritionBasis, NutritionResult, Nutrients, SourceRef
from fridge_nutrition import LEGACY, Item, NutritionError, Result, calculate, kj_to_kcal


@dataclass(frozen=True)
class T06Calculation:
    public_result: NutritionResult
    # fiber_g不在旧公共DTO中，完整核心结果须随分析快照保留。
    calculation: Result


def _amount(value, field):
    if value is None:
        return
    if not isinstance(value, str):
        raise NutritionError('INVALID_DECIMAL_INPUT', field)
    TypeAdapter(Amount).validate_python(value)


def estimate_portions(items: list[Item], sources: list[SourceRef]) -> T06Calculation:
    """原始参考与明确份量输入；返回最终份量，消费方不得再次乘重量。"""
    for index, item in enumerate(items):
        for field, value in [('quantity', item.quantity.value), ('basis', item.basis.quantity)]:
            _amount(value, f'items.{index}.{field}')
        for name, nutrient in item.nutrients.items():
            _amount(nutrient.value, f'items.{index}.nutrients.{name}')
        if item.density:
            _amount(item.density.grams_per_ml, f'items.{index}.density')
    result = calculate(items, LEGACY)
    if result.error:
        raise NutritionError(result.error.code, result.error.field)
    names = Nutrients.model_fields
    # 旧Amount输出边界同样显式校验，不截断大结果。
    values = {name: result.nutrients[name] for name in names}
    for name, value in values.items():
        _amount(value, f'result.{name}')
    public = NutritionResult(nutrients=Nutrients(**values),
        basis=NutritionBasis(kind='actual_portion', quantity='1', unit='serving'),
        sources=sources, missing_fields=list(result.missing_fields), estimated=True)
    return T06Calculation(public, result)


__all__ = ['T06Calculation', 'estimate_portions', 'kj_to_kcal']
