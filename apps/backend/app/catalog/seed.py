"""Validate draft seed data offline. Deliberately offers no database import command."""

from typing import Annotated, Literal

from fridge_bridge.contracts import DTO, ID
from pydantic import AfterValidator, field_validator, model_validator

from app.catalog.schemas import NORMALIZER_VERSION, CatalogQuery, Name, Version, normalize_name


def _storage_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Catalog text cannot contain NUL")
    return value


SeedText = Annotated[Name, AfterValidator(_storage_text)]


class CategorySeed(DTO):
    category_id: ID
    name: SeedText
    version: Version


class FoodSeed(DTO):
    food_id: ID
    name: SeedText
    category_id: ID
    version: Version


class AliasSeed(DTO):
    alias_id: ID
    name: SeedText
    food_id: ID
    version: Version


class SeedDraft(DTO):
    example_only: Literal[True]
    source_ref: SeedText
    source_version: SeedText
    normalizer_version: Literal["nfkc-casefold-space-1"] = NORMALIZER_VERSION
    locale: str
    categories: list[CategorySeed]
    foods: list[FoodSeed]
    aliases: list[AliasSeed]

    @field_validator("locale")
    @classmethod
    def valid_locale(cls, value: str) -> str:
        # Validate even when no food/alias rows exist; reuse the current query rules.
        return CatalogQuery(name="seed-locale-validation", locale=value).locale

    @model_validator(mode="after")
    def consistent_references(self):
        for rows, key in (
            (self.categories, "category_id"),
            (self.foods, "food_id"),
            (self.aliases, "alias_id"),
        ):
            ids = [getattr(row, key) for row in rows]
            if len(ids) != len(set(ids)):
                raise ValueError("Duplicate seed identity")
        categories = {row.category_id for row in self.categories}
        foods = {row.food_id for row in self.foods}
        for food in self.foods:
            if food.category_id not in categories:
                raise ValueError("Missing category")
            CatalogQuery(name=food.name, locale=self.locale)
        alias_targets = set()
        for alias in self.aliases:
            if alias.food_id not in foods:
                raise ValueError("Missing alias target")
            CatalogQuery(name=alias.name, locale=self.locale)
            # A draft contains global aliases in one locale. Mirror the model's
            # global unique index while allowing the same name for different foods.
            key = (normalize_name(alias.name), self.locale, alias.food_id)
            if key in alias_targets:
                raise ValueError("Duplicate normalized alias target")
            alias_targets.add(key)
        return self
