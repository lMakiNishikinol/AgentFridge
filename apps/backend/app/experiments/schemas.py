from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.protocol import DTO

ExperimentState = Literal["saved", "tried", "rated", "promoted", "discarded"]


class ExperimentQuery(BaseModel):
    """实验列表：household 范围，按 updated_at 倒序，offset 由客户端显式给出。"""

    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    state: ExperimentState | None = None


class ExperimentCreate(DTO):
    """从已通过复核的 meal 提案派生一个候选版本；同一 result_ref+option_id 幂等。"""

    result_ref: str = Field(min_length=1, max_length=64)
    option_id: str | None = Field(default=None, min_length=1, max_length=64)


class ExperimentChange(DTO):
    """配方改动项：``from`` 是 Python 关键字，入参沿用契约字段名。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    field: str = Field(min_length=1, max_length=64)
    from_: Any = Field(default=None, alias="from")
    to: Any = None


class ExperimentTrialInput(DTO):
    made_at: datetime
    changes: list[ExperimentChange] = Field(default_factory=list)
    note: str | None = Field(default=None, max_length=2000)


class ExperimentRatingInput(DTO):
    score: int = Field(ge=1, le=5)
    tasty: bool | None = None
    comment: str | None = Field(default=None, max_length=2000)


class ExperimentTrial(BaseModel):
    trial_ref: str
    version: int
    made_at: datetime
    changes: list[dict] = Field(default_factory=list)
    note: str | None = None
    created_at: datetime


class ExperimentRating(BaseModel):
    rating_ref: str
    version: int
    score: int
    tasty: bool | None = None
    comment: str | None = None
    created_at: datetime


class ExperimentSummary(BaseModel):
    """列表项：不返回体积较大的 payload 与逐条试做/评分。"""

    experiment_ref: str
    state: ExperimentState
    title: str | None = None
    version: int
    recipe_id: str | None = None
    result_ref: str | None = None
    trial_count: int = 0
    # 只给当前版本的最近一次评分：改版后旧评分不会出现在这里。
    latest_rating: ExperimentRating | None = None
    created_at: datetime
    updated_at: datetime


class ExperimentDetail(ExperimentSummary):
    trials: list[ExperimentTrial] = Field(default_factory=list)
    ratings: list[ExperimentRating] = Field(default_factory=list)
    payload: dict = Field(default_factory=dict)


class ExperimentPage(BaseModel):
    items: list[ExperimentSummary] = Field(default_factory=list)
    total: int = 0


class ExperimentPromotion(ExperimentDetail):
    """转历史回执：重复调用不改库，只把 already_promoted 置真。"""

    already_promoted: bool = False
