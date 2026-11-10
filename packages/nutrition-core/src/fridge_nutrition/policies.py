"""A确认的实现配置，不提供公共注册/发布入口。"""
from dataclasses import dataclass
from decimal import Context, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext

from .types import NutritionError, Versions

LEGACY = Versions('t06-decimal28-v1', 't06-4dp-half-even-v1', 't06-display-4dp-v1')
ANALYSIS = Versions('nutrition-decimal50-v1', 'nutrition-2dp-half-up-v1', 'nutrition-display-2dp-v1')
REGISTERED_POLICIES = (LEGACY, ANALYSIS)


@dataclass(frozen=True)
class Policy:
    precision: int
    places: int
    rounding: str

    def context(self):
        # 新建Context，不继承调用方的 traps、Emax、flags 或舍入方式。
        return localcontext(Context(prec=self.precision, rounding=self.rounding))


def resolve(versions: Versions) -> Policy:
    if versions == LEGACY:
        return Policy(28, 4, ROUND_HALF_EVEN)
    if versions == ANALYSIS:
        return Policy(50, 2, ROUND_HALF_UP)
    raise NutritionError('POLICY_VERSION_MISMATCH', 'versions')


def verify_versions(actual: Versions, expected: Versions) -> None:
    """核对回显与期望的完整组合；不验证授权或代替A的公共版本注册。"""
    resolve(actual)
    resolve(expected)
    if actual != expected:
        raise NutritionError('POLICY_VERSION_MISMATCH', 'versions')
