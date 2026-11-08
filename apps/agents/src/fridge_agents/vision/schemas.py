from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from fridge_bridge.vision import VisionObservation, VisionRequest

from fridge_agents.errors import AgentError


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Food(StrictModel):
    food_name: str = Field(min_length=1, max_length=255)
    category: Literal["蔬菜", "水果", "肉蛋奶", "谷物", "零食", "其他", "不确定"]
    count: int | None = Field(ge=1, le=1000000, strict=True)
    status: Literal["identified", "uncertain"]
    alternatives: list[str] = Field(max_length=10)
    reason: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def consistent_identity(self):
        if (self.status == "uncertain") != (self.food_name == "不确定"):
            raise ValueError("不确定食品必须使用 uncertain 和名称“不确定”")
        if self.status == "uncertain" and self.category != "不确定":
            raise ValueError("身份不确定时，类别也必须标记为不确定")
        return self


class FoodBatch(StrictModel):
    foods: list[Food] = Field(max_length=100)


class VisionInput(StrictModel):
    request: VisionRequest
    # media_ref → 本地文件；仅由可信调用方提供，不由模型生成。
    local_images: dict[str, Path]


class VisionResult(StrictModel):
    mode: Literal["live", "replay", "test"]
    response: VisionObservation | None = None
    foods: list[Food] = Field(default_factory=list)
    error: AgentError | None = None
