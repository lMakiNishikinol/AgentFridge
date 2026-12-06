from pathlib import Path
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_serializer, model_validator
from fridge_bridge.vision import VisionObservation, VisionRequest

from fridge_agents.errors import AgentError


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class Food(StrictModel):
    food_name: str = Field(min_length=1, max_length=255)
    category: Literal["蔬菜", "水果", "肉蛋奶", "谷物", "零食", "熟菜", "其他", "不确定"]
    food_form: Literal["ingredient", "prepared_dish", "unknown"] = "unknown"
    visible_ingredients: list[Name] = Field(default_factory=list, max_length=30)
    count: int | None = Field(ge=1, le=1000000, strict=True)
    status: Literal["identified", "uncertain"]
    alternatives: list[Name] = Field(max_length=10)
    reason: str = Field(min_length=1, max_length=2000)
    # 兼容历史响应；新提示词要求 uncertain 项解释证据缺口和补拍方式。
    evidence_gaps: list[Name] = Field(default_factory=list, max_length=10)
    reshoot_hint: str | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode="after")
    def consistent_identity(self):
        if (self.status == "uncertain") != (self.food_name == "不确定"):
            raise ValueError("不确定食品必须使用 uncertain 和名称“不确定”")
        if self.status == "uncertain" and self.category != "不确定":
            raise ValueError("身份不确定时，类别也必须标记为不确定")
        if self.status == "identified" and self.category == "不确定":
            raise ValueError("已识别食品不能使用不确定类别")
        if self.status == "identified" and self.alternatives:
            raise ValueError("仍有身份候选时应返回 uncertain")
        if self.status == "identified" and self.food_form == "prepared_dish" and self.category != "熟菜":
            raise ValueError("已识别熟菜必须使用熟菜类别")
        if self.food_form == "prepared_dish" and self.count is not None:
            raise ValueError("熟菜不能用食材个数表示份量，count 必须为 null")
        if self.category == "熟菜" and self.food_form != "prepared_dish":
            raise ValueError("熟菜必须标记为 prepared_dish")
        return self


class NonFoodEvidence(StrictModel):
    object_name: Name
    visible_reason: str = Field(min_length=1, max_length=500)


class FoodBatch(StrictModel):
    foods: list[Food] = Field(max_length=100)
    non_food_evidence: NonFoodEvidence | None = None

    @model_validator(mode="after")
    def separate_food_evidence(self):
        if self.foods and self.non_food_evidence is not None:
            raise ValueError("明确非食品证据不得与食品候选同时返回")
        return self


class NameNormalization(StrictModel):
    original: Name
    standard: Name
    basis: Literal["exact_alias", "unchanged", "uncertain"]
    rule_id: Name | None = None
    version: Name

    @model_validator(mode="after")
    def coherent_basis(self):
        if self.basis == "exact_alias":
            if self.rule_id is None or self.original == self.standard:
                raise ValueError("别名转换必须有规则依据及实际名称变化")
        elif self.rule_id is not None or self.original != self.standard:
            raise ValueError("未转换或未知名称不能声明转换规则")
        if self.basis == "uncertain" and self.original != "不确定":
            raise ValueError("未知名称依据必须对应不确定观察")
        return self


class ObservedFood(Food):
    """①内部扩展，不进入公共 R01，不代表已写入食品目录。"""

    raw_model_name: Name
    standard_name: Name | None
    normalization: NameNormalization
    raw_visible_ingredients: list[Name] = Field(default_factory=list, max_length=30)
    ingredient_normalizations: list[NameNormalization] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def coherent_name_evidence(self):
        if (self.status == "uncertain") != (self.normalization.basis == "uncertain"):
            raise ValueError("身份状态与规范化依据不一致")
        if self.normalization.original != self.raw_model_name:
            raise ValueError("模型原名与规范化依据不一致")
        if self.normalization.standard != self.food_name:
            raise ValueError("规范化目标与观察名称不一致")
        expected_name = self.food_name if self.status == "identified" else None
        if self.standard_name != expected_name:
            raise ValueError("内部规范名与身份状态不一致")
        if [item.original for item in self.ingredient_normalizations] != self.raw_visible_ingredients:
            raise ValueError("原料原始观察与规范化轨迹不一致")
        normalized = list(dict.fromkeys(item.standard for item in self.ingredient_normalizations))
        if normalized != self.visible_ingredients:
            raise ValueError("可见原料与规范化目标不一致")
        return self


class ReviewIssue(StrictModel):
    code: Literal["item_separation", "leftover_confirmation_scope"]
    food_indices: list[Annotated[int, Field(strict=True, ge=0)]] = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=1000)


class VisionProvenance(StrictModel):
    model_request_id: Name
    model: Name
    prompt_version: Name
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt_applied: bool
    normalization_version: Name
    # 历史输出缺失时保持未知，不回填当前实现版本。
    mapping_version: Name | None = None
    raw_response_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    timestamp_basis: Literal["received_at", "replayed_at"]
    original_completed_at: AwareDatetime | None = None


class VisionInput(StrictModel):
    request: VisionRequest
    # media_ref → 本地文件；仅由可信调用方提供，不由模型生成。
    local_images: dict[str, Path]
    confirmed_leftover: bool | None = Field(default=None, strict=True)


class VisionResult(StrictModel):
    mode: Literal["live", "replay", "test"]
    response: VisionObservation | None = None
    foods: list[ObservedFood] = Field(default_factory=list)
    review_issues: list[ReviewIssue] = Field(default_factory=list)
    provenance: VisionProvenance | None = None
    error: AgentError | None = None
    non_food_evidence: NonFoodEvidence | None = None

    @model_serializer(mode="wrap")
    def preserve_existing_observation_shape(self, serialize):
        payload = serialize(self)
        if self.non_food_evidence is None:
            payload.pop("non_food_evidence", None)
        return payload

    @model_validator(mode="after")
    def one_outcome(self):
        if (self.response is None) == (self.error is None):
            raise ValueError("识图结果必须且只能包含一个 response 或 error")
        if self.non_food_evidence is not None and (
            self.response is None or self.response.state != "no_food_evidence" or self.foods
        ):
            raise ValueError("非食品证据须绑定无食品项的有效观察")
        if self.error is not None and (self.foods or self.review_issues):
            raise ValueError("失败结果不能同时包含成功观察")
        if self.response is None:
            return self
        items = self.response.items
        if len(self.foods) != len(items):
            raise ValueError("foods 与 R01 items 必须同序且等长")
        review_codes = {"item_separation", "leftover_confirmation_scope"}
        indexed_codes = [set() for _ in items]
        for issue in self.review_issues:
            for index in issue.food_indices:
                if index >= len(items):
                    raise ValueError("复核问题下标超出本次观察范围")
                indexed_codes[index].add(issue.code)
        all_gaps = set()
        for index, (food, item) in enumerate(zip(self.foods, items, strict=True)):
            if self.provenance is not None and any(
                    trace.version != self.provenance.normalization_version
                    for trace in [food.normalization, *food.ingredient_normalizations]):
                raise ValueError("食品或原料规范化版本与结果追溯版本不一致")
            gaps = set(item.information_gaps)
            if food.status == "identified":
                if food.standard_name is None or item.name != food.standard_name:
                    raise ValueError("同位置食品的规范名称与 R01 名称不一致")
                if "name" in gaps:
                    raise ValueError("已识别食品不能同时声明名称未知")
            elif food.standard_name is not None or item.name is not None or "name" not in gaps:
                raise ValueError("未知食品必须保留空名称与名称缺口")
            if item.category == "unknown" and "category" not in gaps:
                raise ValueError("未知分类必须声明分类缺口")
            if gaps & review_codes != indexed_codes[index]:
                raise ValueError("逐项复核缺口与复核问题定位不一致")
            if item.quantity is None:
                if item.unit is not None or "quantity" not in gaps:
                    raise ValueError("未知业务数量必须单位为空并保留数量缺口")
            else:
                if (food.count is None or Decimal(item.quantity) != food.count
                        or item.unit != "piece" or "quantity" in gaps):
                    raise ValueError("业务数量与本次观察的可见个数不一致")
                if "item_separation" in indexed_codes[index]:
                    raise ValueError("待分离食品不能输出可应用的业务数量")
            all_gaps.update(gaps)
        if set(self.response.missing_fields) != all_gaps:
            raise ValueError("整体信息缺口与逐项信息缺口不一致")
        expected_state = ("no_food_evidence" if not items else
                          "needs_input" if all_gaps else "identified")
        if self.response.state != expected_state:
            raise ValueError("R01 整体状态与本次逐项观察不一致")
        return self
