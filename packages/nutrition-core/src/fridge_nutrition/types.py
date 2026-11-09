"""纯算术输入；不承载授权、目录匹配或数据库事实。"""
from dataclasses import dataclass, field
from typing import Mapping


@dataclass(frozen=True)
class Versions:
    calculation_version: str
    rounding_version: str
    display_version: str


@dataclass(frozen=True)
class Nutrient:
    value: str | None
    unit: str


@dataclass(frozen=True)
class Quantity:
    value: str | None
    unit: str | None


@dataclass(frozen=True)
class Basis:
    kind: str
    quantity: str | None
    unit: str | None


@dataclass(frozen=True)
class Density:
    grams_per_ml: str
    food_ref: str
    source_ref: str
    source_version: str


@dataclass(frozen=True)
class Item:
    item_ref: str
    food_ref: str
    nutrients: Mapping[str, Nutrient]
    basis: Basis
    quantity: Quantity
    density: Density | None = None


@dataclass(frozen=True)
class Error:
    code: str
    field: str


class NutritionError(ValueError):
    def __init__(self, code: str, field: str):
        self.detail = Error(code, field)
        super().__init__(f"{code}: {field}")


@dataclass(frozen=True)
class Result:
    status: str
    nutrients: Mapping[str, str | None]
    units: Mapping[str, str]
    versions: Versions
    missing_fields: tuple[str, ...] = ()
    error: Error | None = None
    # 输入副本保留原始字符串，绝不由输出值反推资料精度。
    raw_items: tuple[dict, ...] = field(default_factory=tuple)
