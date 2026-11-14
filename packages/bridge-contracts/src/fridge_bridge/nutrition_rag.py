"""Transport for nutrition candidate discovery; numeric food facts stay with the catalog."""

import hashlib
import json
from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

FoodState = Literal["raw", "cooked", "packaged"]
RecordId = Annotated[str, Field(min_length=1, max_length=255)]
FoodName = Annotated[str, Field(min_length=1, max_length=255)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)


class NutritionIdentity(Model):
    record_id: RecordId
    food_name: FoodName
    food_state: FoodState
    aliases: list[FoodName] = Field(default_factory=list)


def nutrition_catalog_id(records: Iterable[NutritionIdentity]) -> str:
    identities = sorted(records, key=lambda record: record.record_id)
    encoded = json.dumps(
        [record.model_dump(mode="json") for record in identities],
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class NutritionSearchRequest(Model):
    query: FoodName
    catalog_id: Digest
    catalog_size: int = Field(ge=1, strict=True)
    food_state: FoodState | None = None
    top_k: int = Field(default=5, ge=1, le=20, strict=True)


class NutritionHit(Model):
    record_id: RecordId
    score: float = Field(ge=-1.00001, le=1.00001, allow_inf_nan=False)


class NutritionSearchResponse(Model):
    data: list[NutritionHit] = Field(max_length=20)
    request_id: str
