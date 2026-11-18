"""② 是本模块的独立契约，不擅自新增/替换团队公共业务 API。"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, field_serializer, model_validator

from fridge_agents.errors import AgentError
from fridge_agents.analysis.rag.schemas import RagResult

Nonnegative = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
# 本模块重量边界，防止有限但极大的值触发 Decimal/输出溢出；不是营养建议。
Positive = Annotated[Decimal, Field(gt=0, le=Decimal("1000000000"),
                                   max_digits=18, decimal_places=8, allow_inf_nan=False)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Source(Model):
    source_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: HttpUrl
    version: str = Field(min_length=1)

    @field_serializer("url")
    def serialize_url(self, value: HttpUrl) -> str:
        """来源随图状态写入 checkpoint 时使用字符串表示。"""
        return str(value)


class Nutrients(Model):
    energy_kcal: Nonnegative | None = None
    protein_g: Nonnegative | None = None
    fat_g: Nonnegative | None = None
    carbohydrate_g: Nonnegative | None = None
    fiber_g: Nonnegative | None = None
    sodium_mg: Nonnegative | None = None


class NutritionRecord(Model):
    record_id: str = Field(min_length=1)
    food_name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    food_state: Literal["raw", "cooked", "packaged"]
    basis: Literal["per_100g"] = "per_100g"
    nutrients: Nutrients
    source: Source


class StorageRule(Model):
    rule_id: str = Field(min_length=1)
    food_name: str = Field(min_length=1)
    food_state: Literal["raw", "cooked", "packaged"]
    storage: Literal["fridge", "freezer", "room"]
    opened: bool
    min_temperature_c: Decimal = Field(allow_inf_nan=False)
    max_temperature_c: Decimal = Field(allow_inf_nan=False)
    anchor: Literal["stored_at", "opened_at"]
    min_days: int = Field(ge=0, strict=True)
    max_days: int = Field(ge=0, strict=True)
    source: Source

    @model_validator(mode="after")
    def ordered_ranges(self):
        if self.min_days > self.max_days or self.min_temperature_c > self.max_temperature_c:
            raise ValueError("保存建议的范围上下限颠倒")
        if self.anchor == "opened_at" and not self.opened:
            raise ValueError("未开封规则不能从开封时刻起算")
        return self


class Catalog(Model):
    mode: Literal["reference", "fixture"] = "reference"
    nutrition: list[NutritionRecord] = Field(default_factory=list)
    storage: list[StorageRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_ids(self):
        for records, field in [(self.nutrition, "record_id"), (self.storage, "rule_id")]:
            if len({getattr(item, field) for item in records}) != len(records):
                raise ValueError("资料目录的记录 ID 重复")
        return self


class AnalysisInput(Model):
    request_id: str = Field(min_length=1)
    food_name: str = Field(min_length=1)
    question: str | None = Field(default=None, min_length=1, max_length=2000)
    product_sku: str | None = Field(default=None, min_length=1, max_length=255)
    food_id: str | None = Field(default=None, min_length=1)
    brand: str | None = Field(default=None, min_length=1)
    recipe_id: str | None = Field(default=None, min_length=1)
    food_part: str | None = Field(default=None, min_length=1)
    edible_portion: str | None = Field(default=None, min_length=1)
    storage_rule_id: str | None = Field(default=None, min_length=1)
    food_state: Literal["raw", "cooked", "packaged"] | None = None
    confirmed_leftover: bool = Field(default=False, strict=True)
    leftover_history: "LeftoverHistory | None" = None
    weight_g: Positive | None = None
    nutrition_record_id: str | None = None
    storage: Literal["fridge", "freezer", "room"] | None = None
    temperature_c: Decimal | None = Field(default=None, allow_inf_nan=False)
    opened: bool | None = None
    stored_at: AwareDatetime | None = None
    opened_at: AwareDatetime | None = None
    # 已由调用方核实的包装日期，不直接相信模型猜出的日期。
    label_expiry_date: date | None = None
    label_source: Source | None = None
    as_of: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def coherent_dates(self):
        if (self.label_expiry_date is None) != (self.label_source is None):
            raise ValueError("包装日期必须同时提供可追溯来源")
        if any(value and value > self.as_of for value in [self.stored_at, self.opened_at]):
            raise ValueError("放入/开封时间不能晚于本次分析时间")
        if self.opened is False and self.opened_at is not None:
            raise ValueError("未开封食品不能带有开封时间")
        if self.leftover_history is not None:
            if not self.confirmed_leftover:
                raise ValueError("保存历史只用于已确认的剩菜")
            if self.leftover_history.cooked_at and self.leftover_history.cooked_at > self.as_of:
                raise ValueError("烹调时间不能晚于分析时间")
            if (self.stored_at and self.leftover_history.cooked_at
                    and self.stored_at < self.leftover_history.cooked_at):
                raise ValueError("剩菜放入时间不能早于烹调时间")
            if self.leftover_history.cooked_at and self.leftover_history.room_minutes is not None:
                elapsed = (self.as_of - self.leftover_history.cooked_at).total_seconds() / 60
                if self.leftover_history.room_minutes > elapsed:
                    raise ValueError("累计室温时长不能超过烹调后总时长")
        return self


class LeftoverHistory(Model):
    cooked_at: AwareDatetime | None = None
    room_minutes: int | None = Field(default=None, ge=0, le=1000000, strict=True)
    ambient_max_c: Decimal | None = Field(default=None, allow_inf_nan=False)
    # 调用方确认已覆盖所有取出/回放冰箱的历史，非模型猜测。
    history_complete: bool | None = Field(default=None, strict=True)
    cold_chain_confirmed: bool | None = Field(default=None, strict=True)
    fully_cooked_confirmed: bool | None = Field(default=None, strict=True)
    ordinary_cooked_dish_confirmed: bool | None = Field(default=None, strict=True)
    spoilage_reported: bool | None = Field(default=None, strict=True)
    handling_pattern: Literal["fresh_or_refrigerated", "other"] | None = None


class LeftoverAdvice(Model):
    decision: Literal["conditional_storage", "do_not_store", "needs_input"]
    reasons: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    recommended_use_by_min: AwareDatetime | None = None
    recommended_use_by_max: AwareDatetime | None = None
    remaining_hours_max: Nonnegative | None = None
    sources: list[Source] = Field(default_factory=list)
    policy_version: str = "household-leftovers-2"
    notice: str = "依据调用方确认的保存历史给出条件化建议，不能通过照片证明实际安全；重新入冰箱或复热不重置计时。"


class StorageAdvice(Model):
    label_expiry_date: date | None = None
    # 建议窗口不是确定的实际失效时刻，不返回 safe/unsafe 结论。
    recommended_use_by_min: AwareDatetime | None = None
    recommended_use_by_max: AwareDatetime | None = None
    rule_id: str | None = None
    sources: list[Source] = Field(default_factory=list)
    notice: str = "仅为所给条件下的保存参考，不能确定食品实际是否安全；包装日期不替代开封后规则。"


class AnalysisResult(Model):
    request_id: str | None = None
    food_name: str | None = None
    mode: Literal["reference", "fixture"]
    status: Literal["ready", "needs_input", "error"] = Field(
        description="整体处理完成度，不是安全结论；即使 error/needs_input 也须优先读取 leftover_advice 的拒绝判断")
    nutrition_record_id: str | None = None
    nutrition_per_100g: Nutrients | None = None
    nutrition_for_weight: Nutrients | None = None
    weight_g: Positive | None = None
    nutrition_sources: list[Source] = Field(default_factory=list)
    storage_advice: StorageAdvice = Field(default_factory=StorageAdvice)
    missing_fields: list[str] = Field(default_factory=list)
    nutrition_candidates: list[str] = Field(default_factory=list)
    error: AgentError | None = None
    rag: RagResult | None = None
    leftover_advice: LeftoverAdvice | None = None
    # 完整独立契约，不向公共DTO添加字段；本地计算不生成发布回执。
    input_snapshot: dict | None = None
    reference_queries: dict = Field(default_factory=dict)
    calculation_versions: dict | None = None
    calculation_error: dict | None = None
    confirmation_status: str | None = None


AnalysisInput.model_rebuild()
