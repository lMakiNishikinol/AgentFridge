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

    def search_card(self):
        """The text that Bailian vectorizes, and the text the reranker scores.

        Steps are deliberately excluded: measured on the 605-recipe corpus they
        dilute the name/material signal (hit@1 23/24 with steps vs 24/24 without),
        while the full recipe still travels as context. Keep this template stable
        unless the relevance threshold is recalibrated.
        """
        materials = "、".join(material.name for material in self.materials[:8])
        tastes = "/".join(TASTE_LABELS[taste] for taste in self.preference) or "未标注"
        return f"菜名：{self.name}；菜系：{self.cuisine or '家常'}；口味：{tastes}；主料：{materials}"

    def embedding_text(self):
        """Retained for every caller that embeds a recipe."""
        return self.search_card()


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
    # Rerank relevance floor. None means "use the service default"; 0.0 disables
    # the gate. A cosine threshold cannot do this job: measured top-1 cosine
    # ranges overlap between answerable and out-of-corpus requests.
    min_relevance: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)


class SearchHit(Model):
    recipe_id: Digest
    recipe: Recipe
    source: Source
    # Vector similarity, unchanged in meaning. Result order comes from the
    # reranker when `retrieval.reranked` is true, so do not re-sort on score.
    score: float = Field(ge=-1.00001, le=1.00001, allow_inf_nan=False)


class RetrievalInfo(Model):
    recall_k: int = Field(ge=1, le=500)
    recalled: int = Field(ge=0, le=500)
    reranked: bool = False
    # No gate was applied when `threshold` is null (reranker unavailable).
    threshold: float | None = Field(default=None, ge=0, le=1)
    top_score: float | None = Field(default=None, ge=0, le=1)
    rejected: bool = False
    degraded: bool = False


class SearchData(Model):
    items: list[SearchHit]
    embedding_model: str
    embedding_profile: Digest
    retrieval: RetrievalInfo | None = None


class RagError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
