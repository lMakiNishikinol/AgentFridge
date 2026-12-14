"""仅限图内的条件与模型输出；不扩展公共业务契约。"""

import json
from datetime import date
from typing import Literal, Protocol

from fridge_bridge.business import HealthChanges, InferredUpdate, Name, Text
from fridge_bridge.contracts import DTO, ID
from pydantic import Field, JsonValue, model_validator

from fridge_agents.planning.meal_evidence import LeftoverEvidence


class StructuredModel(Protocol):
    def __call__(self, schema: type[DTO], instruction: str, data: dict) -> DTO: ...


class LangChainStructuredModel:
    """复用调用方已配置的 ChatModel，凭据与模型权限由装配方管理。"""

    def __init__(self, chat_model):
        self.chat_model = chat_model

    def __call__(self, schema, instruction, data):
        result = self.chat_model.with_structured_output(schema).invoke(
            [
                {"role": "system", "content": instruction},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ]
        )
        return schema.model_validate(result)


class NumericEvidence(DTO):
    number: Text
    unit: Text
    quote: Text


class HealthExtraction(DTO):
    changes: HealthChanges | None = None
    field_quotes: dict[str, Text] = Field(default_factory=dict)
    field_actions: dict[str, Literal["set", "clear", "correct"]] = Field(default_factory=dict)
    field_scopes: dict[str, Literal["personal", "family", "current"]] = Field(default_factory=dict)
    field_certainty: dict[str, Literal["certain", "uncertain"]] = Field(default_factory=dict)
    numeric_evidence: dict[str, NumericEvidence] = Field(default_factory=dict)
    clear_fields: list[str] = Field(default_factory=list, max_length=20)
    current_excluded_foods: list[Name] = Field(default_factory=list, max_length=100)
    current_preferences: list[Name] = Field(default_factory=list, max_length=100)
    current_quote: Text | None = None
    missing_fields: list[Name] = Field(default_factory=list, max_length=30)
    question: Text | None = None

    @model_validator(mode="after")
    def question_required(self):
        if self.missing_fields and not self.question:
            raise ValueError("缺项需要具体补问")
        return self


class PreferenceHistory(DTO):
    """可信调用层汇总的有效日，不由模型编造。日期已按家庭时区归日。"""

    effective_dates: list[date] = Field(default_factory=list, max_length=366)
    preferred_recipe_ids: list[ID] = Field(default_factory=list, max_length=100)
    recent_recipe_ids: list[ID] = Field(default_factory=list, max_length=100)
    effective_inferences: list[InferredUpdate] = Field(
        default_factory=list, max_length=100
    )


class RankingPolicy(DTO):
    immature_history_weight: float = Field(default=0.1, ge=0, le=1, allow_inf_nan=False)
    mature_history_weight: float = Field(default=1.0, ge=0, le=1, allow_inf_nan=False)
    history_days: int = Field(default=7, ge=1, le=366)
    maturity_ramp_days: int = Field(default=3, ge=1, le=366)
    expiry_weight: float = Field(default=0.4, ge=0, le=1, allow_inf_nan=False)
    explicit_preference_weight: float = Field(
        default=0.3, ge=0, le=1, allow_inf_nan=False
    )
    diversity_weight: float = Field(default=0.2, ge=0, le=1, allow_inf_nan=False)
    time_weight: float = Field(default=0.1, ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def maturity(self):
        if self.immature_history_weight > self.mature_history_weight:
            raise ValueError("不成熟历史不能高于成熟历史权重")
        return self


class RecipeFacts(DTO):
    """A/调用层提供的已核实资料补充；RAG 当前未提供这些字段。"""

    required_equipment: list[Name] = Field(max_length=30)
    minutes: int = Field(ge=1, le=1440, strict=True)
    servings: int = Field(ge=1, le=100, strict=True)


class MealConditions(DTO):
    required_lot_ids: list[ID] = Field(default_factory=list, max_length=100)
    leftover_evidence: dict[ID, LeftoverEvidence] = Field(
        default_factory=dict, max_length=100
    )
    people: int | None = Field(default=None, ge=1, le=100, strict=True)
    available_equipment: list[Name] | None = Field(default=None, max_length=30)
    max_minutes: int | None = Field(default=None, ge=1, le=1440, strict=True)
    excluded_foods: list[Name] = Field(default_factory=list, max_length=100)
    dishes: list[Name] = Field(default_factory=list, max_length=20)
    preferences: list[Name] = Field(default_factory=list, max_length=100)
    pantry: list[Name] = Field(default_factory=list, max_length=100)
    allow_shopping: bool = Field(default=False, strict=True)
    recipe_facts: dict[ID, RecipeFacts] = Field(default_factory=dict, max_length=100)
    history: PreferenceHistory = Field(default_factory=PreferenceHistory)


class RecipeMaterial(DTO):
    name: Name
    amount: str | None = Field(default=None, max_length=160)


class RecipeContent(DTO):
    name: Name
    cuisine: Name | None = None
    materials: list[RecipeMaterial] = Field(min_length=1, max_length=100)
    step: list[Text] = Field(min_length=1, max_length=50)
    preference: list[Name] = Field(default_factory=list, max_length=10)


class ReviewEvidence(DTO):
    fact_id: Text
    field: Text
    action: Literal["set", "clear", "correct"]
    scope: Literal["personal", "family", "current"]
    value: JsonValue
    evidence_span: Text
    number: Text | None = None
    unit: Text | None = None


class ReviewAssessment(DTO):
    """语义复核模型只回答问题，不生成可信版本、身份或通过选项集合。"""

    semantic_ok: bool = Field(strict=True)
    evidence: list[ReviewEvidence] = Field(default_factory=list, max_length=30)
    issues: list[Text] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def consistent(self):
        if self.semantic_ok and self.issues:
            raise ValueError("有语义问题不能判通过")
        if not self.semantic_ok and not self.issues:
            raise ValueError("拒绝时需要具体问题")
        return self
