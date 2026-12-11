from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator

from app.core.pagination import PageQuery
from app.core.protocol import DTO
from app.nutrition.schemas import (
    Basis,
    DateRange,
    Nutrition,
    NutritionInput,
    Reason,
    Text,
    past_date,
)


class RecipeQuery(PageQuery):
    q: str | None = Field(default=None, min_length=1, max_length=100)
    status: Literal["accepted", "prepared", "eaten"] | None = None


class RecipeData(DTO):
    id: str
    name: str
    status: Literal["accepted", "prepared", "eaten"]
    created_at: datetime
    updated_at: datetime
    mode: str
    duration: str
    photo_url: str | None = None
    description: str
    ingredients: list[str]
    steps: list[str]
    nutrition: Nutrition | None
    sources: list[str]
    version: int


class RecipePage(DTO):
    recipes_version: int
    items: list[RecipeData]
    next_cursor: str | None


class VersionAction(DTO):
    expected_version: int = Field(ge=0, strict=True)
    reason: Reason


class RecipeCorrection(VersionAction):
    status: Literal["accepted", "prepared", "eaten"] | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    description: str = Field(max_length=2000)


class RecipeFeedback(VersionAction):
    status: Literal["accepted", "prepared", "eaten"]


class ActualPortionNutrition(NutritionInput):
    basis: Literal["actual_portion"] = "actual_portion"


class IntakeInput(DTO):
    recipe_id: str | None = Field(default=None, min_length=1, max_length=64)
    name: Text
    consumed_on: date
    portion: Basis
    nutrition: ActualPortionNutrition

    _past = field_validator("consumed_on")(past_date)


class IntakeCorrection(IntakeInput, VersionAction):
    pass


class IntakeData(DTO):
    id: str
    recipe_id: str | None
    name: str
    consumed_on: date
    portion: str
    origin: Literal["recipe", "outside"]
    nutrition: Nutrition
    version: int


class RecipeMutationData(DTO):
    item: RecipeData
    deleted: bool
    recipes_version: int


class IntakeCreatedData(DTO):
    item: IntakeData
    recipes_version: int


class IntakeMutationData(IntakeCreatedData):
    deleted: bool


class IntakeQuery(PageQuery, DateRange):
    pass


class IntakePage(DTO):
    recipes_version: int
    items: list[IntakeData]
    next_cursor: str | None


class NutrientTotal(DTO):
    value: str | None
    unit: str
    known_records: int
    unknown_records: int


class IntakeSummary(DTO):
    recipes_version: int
    scope: Literal["household"] = "household"
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"
    start: date
    end: date
    record_count: int
    outside_count: int
    totals: dict[str, NutrientTotal]
    coverage: str = "仅包含本家庭已确认并记录的实际份量；不代表完整饮食或个人摄入。"
