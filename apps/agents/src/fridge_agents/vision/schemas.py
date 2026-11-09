from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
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


class FoodBatch(StrictModel):
    foods: list[Food] = Field(max_length=100)


class NameNormalization(StrictModel):
    original: Name
    standard: Name
    basis: Literal["exact_alias", "unchanged", "uncertain"]
    rule_id: Name | None = None
    version: Name


class ObservedFood(Food):
    """①内部扩展，不进入公共 R01，不代表已写入食品目录。"""

    raw_model_name: Name
    standard_name: Name | None
    normalization: NameNormalization
    raw_visible_ingredients: list[Name] = Field(default_factory=list, max_length=30)
    ingredient_normalizations: list[NameNormalization] = Field(default_factory=list, max_length=30)


class ReviewIssue(StrictModel):
    code: Literal["item_separation", "leftover_confirmation_scope"]
    food_indices: list[int] = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=1000)


class VisionProvenance(StrictModel):
    model_request_id: Name
    model: Name
    prompt_version: Name
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt_applied: bool
    normalization_version: Name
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

    @model_validator(mode="after")
    def one_outcome(self):
        if (self.response is None) == (self.error is None):
            raise ValueError("识图结果必须且只能包含一个 response 或 error")
        if self.error is not None and (self.foods or self.review_issues):
            raise ValueError("失败结果不能同时包含成功观察")
        return self
