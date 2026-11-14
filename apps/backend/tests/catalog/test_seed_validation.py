"""Offline regressions for seed data that would violate catalog storage rules."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.catalog.seed import SeedDraft

SEED = Path(__file__).resolve().parents[2] / "docs/catalog/seed.draft.json"


@pytest.mark.parametrize("second_name", ["西红柿", " 西红柿 ", "ＡＢＣ", "abc", "a  b"])
def test_seed_rejects_same_normalized_alias_and_target(second_name):
    data = json.loads(SEED.read_text(encoding="utf-8"))
    first_name = {"ＡＢＣ": "abc", "abc": "ABC", "a  b": "a b"}.get(second_name, "西红柿")
    data["aliases"][0]["name"] = first_name
    data["aliases"].append(
        {**data["aliases"][0], "alias_id": "alias_duplicate_target", "name": second_name}
    )
    with pytest.raises(ValidationError, match="Duplicate normalized alias target"):
        SeedDraft.model_validate(data)


@pytest.mark.parametrize("locale", ["", "zh_CN", "zh-cn", "not-a-locale"])
def test_empty_seed_still_rejects_invalid_locale(locale):
    data = json.loads(SEED.read_text(encoding="utf-8"))
    data.update(locale=locale, categories=[], foods=[], aliases=[])
    with pytest.raises(ValidationError):
        SeedDraft.model_validate(data)


def test_seed_preserves_same_normalized_alias_for_different_foods():
    data = json.loads(SEED.read_text(encoding="utf-8"))
    data["aliases"][1]["name"] = " ＡＢＣ "
    data["aliases"][2]["name"] = "abc"
    result = SeedDraft.model_validate(data)
    assert result.aliases[1].food_id != result.aliases[2].food_id


@pytest.mark.parametrize("locale", ["zh-CN", "en", "en-US"])
def test_empty_seed_accepts_supported_locale_shape(locale):
    data = json.loads(SEED.read_text(encoding="utf-8"))
    data.update(locale=locale, categories=[], foods=[], aliases=[])
    assert SeedDraft.model_validate(data).locale == locale
