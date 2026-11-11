"""有界、无I/O的原始十进制计算；按传入冻结顺序求和，最终一次量化。"""
import re
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal, DecimalException

from .policies import LEGACY, resolve
from .types import Basis, Density, Item, Nutrient, NutritionError, Quantity, Result, Versions

UNITS = {'energy_kcal': 'kcal', 'protein_g': 'g', 'fat_g': 'g',
         'carbs_g': 'g', 'fiber_g': 'g', 'sodium_mg': 'mg'}


def parse_decimal(value: str, field: str, *, places: int = 8) -> Decimal:
    """只接收原始定点字符串；不strip、不经float、不静默截断。"""
    if not isinstance(value, str) or re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value) is None:
        raise NutritionError('INVALID_DECIMAL_INPUT', field)
    integer, _, fraction = value.partition('.')
    if len(integer) > 14 or len(fraction) > places:
        raise NutritionError('CALCULATION_OUT_OF_RANGE', field)
    return Decimal(value)


def kj_to_kcal(value: str) -> str:
    """兼容真实旧helper的输入域与公式；异常改用核心错误，包装映射由A负责。"""
    # 旧Amount的格式/范围拒绝都对应旧输入验证失败。
    if not isinstance(value, str) or re.fullmatch(r'[0-9]{1,14}(?:\.[0-9]{1,4})?', value) is None:
        raise NutritionError('INVALID_DECIMAL_INPUT', 'energy_kj')
    with resolve(LEGACY).context():
        return format((Decimal(value) / Decimal('4.184')).quantize(Decimal('0.0001')), 'f')


def _positive(value, unit, path, *, basis=False):
    if value is None:
        return None
    result = parse_decimal(value, path)
    if result <= 0:
        raise NutritionError('INVALID_BASIS' if basis else 'INVALID_DECIMAL_INPUT', path)
    if unit == 'g' and result > Decimal('1000000000'):
        raise NutritionError('CALCULATION_OUT_OF_RANGE', path)
    return result


def _grams(amount, unit, item, path, missing):
    if unit == 'g':
        return amount
    if unit == 'ml':
        density = item.density
        if density is None:
            missing.append(path + '.density')
            return None
        if (any(not isinstance(ref, str) or not ref.strip()
                for ref in (density.food_ref, density.source_ref, density.source_version))
                or density.food_ref != item.food_ref):
            raise NutritionError('INVALID_DENSITY_REFERENCE', path + '.density')
        number = _positive(density.grams_per_ml, 'g/ml', path + '.density')
        if number is None:
            missing.append(path + '.density')
            return None
        grams = amount * number
        if grams > Decimal('1000000000'):
            raise NutritionError('CALCULATION_OUT_OF_RANGE', path)
        return grams
    raise NutritionError('UNIT_NOT_SUPPORTED', path + '.unit')


def _factor(item, path, missing):
    basis, quantity = item.basis, item.quantity
    if basis.kind not in {'per_100g', 'per_serving', 'batch', 'actual_portion', 'unspecified'}:
        raise NutritionError('INVALID_BASIS', path + '.basis.kind')
    base = _positive(basis.quantity, basis.unit, path + '.basis.quantity', basis=True)
    amount = _positive(quantity.value, quantity.unit, path + '.quantity.value')
    if basis.kind == 'unspecified':
        missing.append(path + '.basis')
        return None
    if base is None:
        missing.append(path + '.basis.quantity')
    if amount is None:
        missing.append(path + '.quantity.value')
    if basis.unit is None:
        missing.append(path + '.basis.unit')
    if quantity.unit is None:
        missing.append(path + '.quantity.unit')
    if basis.kind == 'per_100g' and (base not in {None, Decimal('100')} or basis.unit not in {None, 'g'}):
        raise NutritionError('INVALID_BASIS', path + '.basis')
    if basis.kind == 'per_serving' and (base not in {None, Decimal('1')} or basis.unit not in {None, 'serving'}):
        raise NutritionError('INVALID_BASIS', path + '.basis')
    if None in (base, amount, basis.unit, quantity.unit):
        return None
    if basis.unit not in {'g', 'ml', 'piece', 'serving'} or quantity.unit not in {'g', 'ml', 'piece', 'serving'}:
        raise NutritionError('UNIT_NOT_SUPPORTED', path + '.quantity.unit')
    if basis.unit == quantity.unit:
        # piece/serving只使用明确同单位基准，绝不推算重量。
        return amount, base
    if basis.unit in {'g', 'ml'} and quantity.unit in {'g', 'ml'}:
        grams_base = _grams(base, basis.unit, item, path + '.basis', missing)
        grams_amount = _grams(amount, quantity.unit, item, path + '.quantity', missing)
        return None if grams_base is None or grams_amount is None else (grams_amount, grams_base)
    raise NutritionError('UNIT_NOT_SUPPORTED', path + '.quantity.unit')


def _normalize(value, source_unit, target, path):
    if source_unit == target:
        return value
    if source_unit == 'kJ' and target == 'kcal':
        return None if value is None else value / Decimal('4.184')
    if source_unit == 'g' and target == 'mg':
        return None if value is None else value * Decimal('1000')
    raise NutritionError('UNIT_NOT_SUPPORTED', path + '.unit')


def calculate(items: list[Item] | tuple[Item, ...], versions: Versions) -> Result:
    """纯核心允许已授权基准；②业务适配仍须限制per_100g＋明确克重。

    缺来源/授权核验不在此函数内；来源真实性、manifest归属及发布由调用层负责。
    """
    raw = ()
    missing = []
    output = {name: None for name in UNITS}
    try:
        policy = resolve(versions)
        if not isinstance(items, (list, tuple)) or not 1 <= len(items) <= 100:
            raise NutritionError('INVALID_ITEM_COUNT', 'items')
        for index, item in enumerate(items):
            if (not isinstance(item, Item) or not isinstance(item.basis, Basis)
                    or not isinstance(item.quantity, Quantity)):
                raise NutritionError('INVALID_ITEM', f'items.{index}')
            if (not isinstance(item.basis.kind, str)
                    or item.basis.unit is not None and not isinstance(item.basis.unit, str)
                    or item.quantity.unit is not None and not isinstance(item.quantity.unit, str)
                    or item.density is not None and not isinstance(item.density, Density)):
                raise NutritionError('INVALID_ITEM', f'items.{index}')
            if not hasattr(item.nutrients, 'items') or any(
                    not isinstance(n, Nutrient) for n in item.nutrients.values()):
                raise NutritionError('INVALID_ITEM', f'items.{index}.nutrients')
        raw = tuple(deepcopy(asdict(item)) for item in items)
        with policy.context():
            totals = {name: Decimal('0') for name in UNITS}
            incomplete = set()
            for index, item in enumerate(items):
                path = f'items.{index}'
                unknown = set(item.nutrients) - UNITS.keys()
                if unknown:
                    raise NutritionError('INVALID_NUTRIENT', path + '.nutrients')
                factor = _factor(item, path, missing)
                for name, unit in UNITS.items():
                    entry = item.nutrients.get(name)
                    field = path + '.nutrients.' + name
                    number = None if entry is None or entry.value is None else parse_decimal(entry.value, field)
                    # 单位在量化前归一；保持 value×amount÷basis 的明确顺序。
                    number = _normalize(number, entry.unit, unit, field) if entry is not None else None
                    if number is None:
                        missing.append(field)
                    if number is None or factor is None:
                        incomplete.add(name)
                    else:
                        amount, base = factor
                        contribution = number * amount / base
                        totals[name] += contribution
            quantum = Decimal('1').scaleb(-policy.places)
            output = {name: None if name in incomplete else format(total.quantize(quantum), 'f')
                      for name, total in totals.items()}
        return Result('needs_input' if missing else 'ready', output, dict(UNITS), versions,
                      tuple(dict.fromkeys(missing)), raw_items=raw)
    except NutritionError as exc:
        return Result('error', {name: None for name in UNITS}, dict(UNITS), versions,
                      error=exc.detail, raw_items=raw)
    except DecimalException:
        from .types import Error
        return Result('error', {name: None for name in UNITS}, dict(UNITS), versions,
                      error=Error('CALCULATION_OUT_OF_RANGE', 'calculation'), raw_items=raw)
