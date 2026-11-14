"""Current module-local DTO; A owns public publication and trusted call wiring."""

import unicodedata
from typing import Annotated, Literal

from fridge_bridge.contracts import DTO, ID
from pydantic import Field, StringConstraints, field_validator, model_validator

NORMALIZER_VERSION = "nfkc-casefold-space-1"
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Version = Annotated[int, Field(strict=True, ge=1)]


def normalize_name(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Food name cannot contain NUL")
    normalized = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    if not normalized or len(normalized) > 255:
        raise ValueError("Invalid normalized food name")
    return normalized


class CatalogQuery(DTO):
    name: Name
    locale: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(?:-[A-Z]{2})?$")] = "zh-CN"

    @field_validator("name")
    @classmethod
    def normalized_name_is_valid(cls, value: str) -> str:
        normalize_name(value)
        return value


class CategoryRef(DTO):
    category_id: ID
    name: Name
    version: Version


class MatchEvidence(DTO):
    kind: Literal["canonical", "global_alias", "household_alias"]
    record_id: ID
    record_version: Version
    matched_text: Name
    source_ref: Name
    source_version: Name


class FoodCandidate(DTO):
    food_id: ID
    food_version: Version
    name: Name
    category: CategoryRef
    evidence: list[MatchEvidence] = Field(min_length=1)


class CatalogResult(DTO):
    query: Name
    normalized_name: Name
    normalizer_version: Literal["nfkc-casefold-space-1"] = NORMALIZER_VERSION
    status: Literal["matched", "ambiguous", "unmatched"]
    candidates: list[FoodCandidate]

    @model_validator(mode="after")
    def consistent_candidates(self):
        count = len(self.candidates)
        expected = "unmatched" if count == 0 else "matched" if count == 1 else "ambiguous"
        if self.status != expected or len({c.food_id for c in self.candidates}) != count:
            raise ValueError("Candidate count and status disagree")
        return self
