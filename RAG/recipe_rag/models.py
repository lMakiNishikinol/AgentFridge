from enum import StrEnum
import hashlib
import json
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator


class Taste(StrEnum):
    sweet = "sweet"
    sour = "sour"
    salty = "salty"
    bitter = "bitter"
    umami = "umami"
    spicy = "spicy"
    numbing = "numbing"
    garlicky = "garlicky"
    smoky = "smoky"
    mild = "mild"


TASTE_LABELS = {
    "sweet": "甜", "sour": "酸", "salty": "咸", "bitter": "苦", "umami": "鲜",
    "spicy": "辣", "numbing": "麻", "garlicky": "蒜香", "smoky": "烟熏", "mild": "清淡",
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)


Name = Annotated[str, Field(min_length=1, max_length=255)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Material(Model):
    name: Name
    amount: Annotated[str, Field(min_length=1, max_length=160)] | None


class Recipe(Model):
    cuisine: Name | None
    name: Name
    materials: list[Material] = Field(min_length=1, max_length=100)
    step: list[Annotated[str, Field(min_length=1, max_length=2000)]] = Field(min_length=1, max_length=80)
    preference: list[Taste] = Field(max_length=10)

    @model_validator(mode="after")
    def unique_preferences(self):
        if len(self.preference) != len(set(self.preference)):
            raise ValueError("Taste labels must be unique")
        return self

    def embedding_text(self):
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class Source(Model):
    site: Literal["meishichina", "douguo", "xiachufang", "howtocook", "aichaxun", "zuocaicai"]
    url: HttpUrl
    fetched_at: AwareDatetime
    content_hash: Digest


class RawRecipe(Model):
    recipe_id: Digest
    source: Source
    recipe: Recipe
    taste_hints: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def source_identity(self):
        if self.recipe_id != hashlib.sha256(str(self.source.url).encode()).hexdigest():
            raise ValueError("Recipe ID must identify the canonical source URL")
        expected = digest({"recipe": self.recipe.model_dump(mode="json"), "taste_hints": self.taste_hints})
        if self.source.content_hash != expected:
            raise ValueError("Source content hash mismatch")
        return self


class RecipeDocument(Model):
    recipe_id: Digest
    recipe: Recipe
    source: Source
    summary_model: Name
    summary_version: Literal["recipe-summary-v1", "recipe-summary-v2-tags"] = "recipe-summary-v1"
    summarized_at: AwareDatetime
    content_hash: Digest

    @model_validator(mode="after")
    def content_identity(self):
        if self.recipe_id != hashlib.sha256(str(self.source.url).encode()).hexdigest():
            raise ValueError("Recipe ID must identify the source URL")
        if self.content_hash != digest(self.recipe.model_dump(mode="json")):
            raise ValueError("Recipe content hash mismatch")
        return self


class SearchRequest(Model):
    query: Annotated[str, Field(min_length=1, max_length=2000)]
    top_k: int = Field(default=5, ge=1, le=50, strict=True)
    cuisine: Name | None = None
    preference: list[Taste] = Field(default_factory=list, max_length=10)
    preference_match: Literal["any", "all"] = "any"
    min_score: float = Field(default=-1.0, ge=-1, le=1, allow_inf_nan=False)


class SearchHit(Model):
    recipe_id: Digest
    recipe: Recipe
    source: Source
    score: float = Field(ge=-1.00001, le=1.00001, allow_inf_nan=False)


class SearchData(Model):
    items: list[SearchHit]
    embedding_model: str
    embedding_profile: Digest


class RagError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
