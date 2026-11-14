"""Reject text that PostgreSQL's driver cannot encode, without opening a DB."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.adapt import Transformer
from psycopg.errors import DataError
from pydantic import ValidationError

from app.catalog.router import router
from app.catalog.schemas import CatalogQuery, normalize_name
from app.catalog.seed import SeedDraft
from app.core.dependencies import current_principal
from app.core.errors import register_error_handlers

SEED = Path(__file__).resolve().parents[2] / "docs/catalog/seed.draft.json"


def test_postgres_driver_rejects_nul_without_a_connection():
    with pytest.raises(DataError, match="NUL"):
        Transformer().as_literal("番\x00茄")


@pytest.mark.parametrize("value", ["\x00", "番\x00茄", "番茄\x00"])
def test_query_and_normalizer_reject_nul(value):
    with pytest.raises(ValidationError):
        CatalogQuery(name=value)
    with pytest.raises(ValueError):
        normalize_name(value)


@pytest.mark.parametrize("field", ["source_ref", "source_version", "category", "food", "alias"])
def test_seed_rejects_nul_in_every_stored_text_field(field):
    data = json.loads(SEED.read_text(encoding="utf-8"))
    if field in {"source_ref", "source_version"}:
        data[field] += "\x00"
    else:
        section = {"category": "categories", "food": "foods", "alias": "aliases"}[field]
        data[section][0]["name"] += "\x00"
    with pytest.raises(ValidationError):
        SeedDraft.model_validate(data)


def test_router_rejects_nul_before_database_access():
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(router)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "synthetic-request"
        return await call_next(request)

    app.dependency_overrides[current_principal] = lambda: Mock(household_id="synthetic_home")
    sessions = Mock(side_effect=AssertionError("invalid input must not reach database"))
    app.state.session_factory = sessions
    with TestClient(app) as client:
        response = client.get("/api/v1/catalog/foods/resolve", params={"name": "番\x00茄"})
    assert response.status_code == 422
    sessions.assert_not_called()
    samples = json.loads((SEED.parent / "responses.example.json").read_text(encoding="utf-8"))
    sample = next(e for e in samples["examples"] if e.get("case") == "invalid_nul_input")
    assert response.json() == sample["body"]
    assert response.json()["ok"] is False and response.json()["data"] is None


@pytest.mark.parametrize("value", ["番茄", " ＡＢＣ  Milk ", "青菜", "a\tb"])
def test_existing_valid_normalization_stays_compatible_with_driver(value):
    normalized = normalize_name(value)
    assert Transformer().as_literal(normalized)
