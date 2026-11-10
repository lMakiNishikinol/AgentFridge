"""Validate draft seed data offline. Deliberately offers no database import command."""

from typing import Literal

from fridge_bridge.contracts import DTO, ID
from pydantic import model_validator

from app.catalog.schemas import NORMALIZER_VERSION, CatalogQuery, Name, Version


class CategorySeed(DTO):
    category_id: ID
    name: Name
    version: Version


class FoodSeed(DTO):
    food_id: ID
    name: Name
    category_id: ID
    version: Version


class AliasSeed(DTO):
    alias_id: ID
    name: Name
    food_id: ID
    version: Version


class SeedDraft(DTO):
    example_only: Literal[True]
    source_ref: Name
    source_version: Name
    normalizer_version: Literal["nfkc-casefold-space-1"] = NORMALIZER_VERSION
    locale: str
    categories: list[CategorySeed]
    foods: list[FoodSeed]
    aliases: list[AliasSeed]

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
        for alias in self.aliases:
            if alias.food_id not in foods:
                raise ValueError("Missing alias target")
            CatalogQuery(name=alias.name, locale=self.locale)
        return self
