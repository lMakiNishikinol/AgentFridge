from datetime import datetime
from typing import Annotated

from pydantic import Field

from app.core.protocol import DTO
from app.model_settings.constants import (
    MODEL_FIELDS,
    MODEL_NAME_MAX_LENGTH,
    MODEL_NAME_PATTERN,
)

# 非空、长度与字符集由同一个 Annotated 类型统一校验，PUT 的三个字段共用。
ModelName = Annotated[
    str, Field(min_length=1, max_length=MODEL_NAME_MAX_LENGTH, pattern=MODEL_NAME_PATTERN)
]


class ModelSettingsPatch(DTO):
    """PUT 请求体：只提交要改的字段，未提交的字段保持原有覆盖状态。"""

    vision_model: ModelName | None = None
    chat_model: ModelName | None = None
    embedding_model: ModelName | None = None

    def provided(self) -> dict[str, str]:
        """取出真正提交的字段；显式 null 视为“不修改”。"""
        dumped = self.model_dump()
        return {field: dumped[field] for field in MODEL_FIELDS if dumped[field] is not None}


class ModelTriple(DTO):
    vision_model: str
    chat_model: str
    embedding_model: str


class ModelSettingsData(DTO):
    effective: ModelTriple
    defaults: ModelTriple
    overridden: bool
    updated_at: datetime | None


class EffectiveModelsData(DTO):
    """运行时拉取用的轻量负载：只给当前生效值与更新时间。"""

    effective: ModelTriple
    updated_at: datetime | None
