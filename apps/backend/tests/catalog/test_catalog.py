import json
import socket
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.schema import CreateIndex, CreateTable

from app.catalog.models import CatalogAlias, CatalogCategory, CatalogFood
from app.catalog.router import router
from app.catalog.schemas import CatalogQuery, CatalogResult, normalize_name
from app.catalog.seed import SeedDraft
from app.catalog.service import lookup_catalog, lookup_statement
from app.core.dependencies import current_principal
from app.core.errors import AppError, register_error_handlers

SEED = Path(__file__).resolve().parents[2] / "docs/catalog/seed.draft.json"


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    original_connect = socket.socket.connect
    original_socketpair = socket.socketpair

    def denied(*args, **kwargs):
        raise AssertionError("Offline catalog tests forbid network connections")

    def local_socketpair(*args, **kwargs):
        # Windows asyncio needs its own local wake-up pair; no service is contacted.
        with monkeypatch.context() as local:
            local.setattr(socket.socket, "connect", original_connect)
            return original_socketpair(*args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket, "socketpair", local_socketpair)


def row(food_id="food_tomato", name="番茄", alias=None):
    food = SimpleNamespace(
        id=food_id,
        canonical_name=name,
        normalized_name=normalize_name(name),
        locale="zh-CN",
        normalizer_version="nfkc-casefold-space-1",
        version=3,
        source_ref="synthetic",
        source_version="1",
    )
    category = SimpleNamespace(id="cat_vegetable", name="蔬菜", version=2)
    return food, category, alias


def alias(record_id="alias_tomato", name="西红柿", household=None):
    return SimpleNamespace(
        id=record_id,
        alias_text=name,
        household_id=household,
        version=4,
        source_ref="synthetic",
        source_version="1",
    )


def factory(rows=(), error=None):
    db = Mock()
    db.execute.return_value.all.return_value = rows
    if error:
        db.execute.side_effect = error

    @contextmanager
    def sessions():
        yield db

    return sessions, db


@pytest.mark.parametrize("name,expected", [(" ＡＢＣ  Milk ", "abc milk"), ("西红柿", "西红柿")])
def test_normalization(name, expected):
    assert normalize_name(name) == expected


@pytest.mark.parametrize("value", ["", "\u3000", "a" * 256])
def test_invalid_names(value):
    with pytest.raises(ValidationError):
        CatalogQuery(name=value)


def test_canonical_and_alias_evidence_are_preserved_without_duplicate_foods():
    global_hit = row(alias=alias(name="番茄"))
    household_hit = row(alias=alias("household_alias_tomato", "番茄", "home_test"))
    sessions, db = factory([global_hit, household_hit, global_hit, household_hit])
    result = lookup_catalog(sessions, "home_test", CatalogQuery(name="番茄"))
    assert result.status == "matched"
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.food_version == 3 and candidate.category.version == 2
    assert len(candidate.evidence) == 3
    assert {(e.kind, e.record_id) for e in candidate.evidence} == {
        ("canonical", "food_tomato"),
        ("global_alias", "alias_tomato"),
        ("household_alias", "household_alias_tomato"),
    }
    assert {e.record_version for e in candidate.evidence} == {3, 4}
    db.execute.assert_called_once()
    db.commit.assert_not_called()
    db.add.assert_not_called()


@pytest.mark.parametrize("reverse_rows", [False, True])
def test_canonical_global_and_household_different_food_ids_are_all_candidates(reverse_rows):
    rows = [
        row("food_canonical", "青菜"),
        row("food_global", "小白菜", alias("alias_global", "青菜")),
        row("food_household", "上海青", alias("alias_household", "青菜", "home_test")),
    ]
    sessions, _ = factory(rows[::-1] if reverse_rows else rows)
    result = lookup_catalog(sessions, "home_test", CatalogQuery(name="青菜"))
    assert result.status == "ambiguous"
    assert [c.food_id for c in result.candidates] == [
        "food_canonical",
        "food_global",
        "food_household",
    ]
    assert [c.evidence[0].kind for c in result.candidates] == [
        "canonical",
        "global_alias",
        "household_alias",
    ]


def test_alias_only_never_claims_canonical_match():
    sessions, _ = factory([row(alias=alias())])
    result = lookup_catalog(sessions, "home_test", CatalogQuery(name="西红柿"))
    assert [e.kind for e in result.candidates[0].evidence] == ["global_alias"]


def test_household_conflict_remains_ambiguous_and_ids_are_sorted():
    sessions, _ = factory(
        [
            row("food_z", "上海青", alias(household="home_test", name="青菜")),
            row("food_a", "小白菜", alias(name="青菜")),
        ]
    )
    result = lookup_catalog(sessions, "home_test", CatalogQuery(name="青菜"))
    assert result.status == "ambiguous"
    assert [c.food_id for c in result.candidates] == ["food_a", "food_z"]
    assert result.candidates[1].evidence[0].kind == "household_alias"


def test_unmatched_is_successful_empty_query():
    sessions, _ = factory()
    result = lookup_catalog(sessions, "home_test", CatalogQuery(name="没有收录的菜"))
    assert result.status == "unmatched" and result.candidates == []


def test_database_failure_is_not_unmatched():
    sessions, _ = factory(error=OperationalError("secret SQL", {}, Exception("secret")))
    with pytest.raises(AppError) as exc:
        lookup_catalog(sessions, "home_test", CatalogQuery(name="番茄"))
    assert (exc.value.status, exc.value.code) == (503, "UPSTREAM_UNAVAILABLE")
    assert "secret" not in exc.value.message


def test_scope_is_required_and_cannot_be_supplied_in_query():
    with pytest.raises(ValidationError):
        CatalogQuery(name="番茄", household_id="foreign")
    sessions = Mock()
    with pytest.raises(AppError):
        lookup_catalog(sessions, "", CatalogQuery(name="番茄"))
    sessions.assert_not_called()


def test_sql_filters_tenant_locale_active_normalizer_and_binds_raw_name():
    statement = lookup_statement("home_private", CatalogQuery(name="' OR 1=1 --"))
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "catalog_aliases.household_id IS NULL OR catalog_aliases.household_id =" in sql
    assert "catalog_aliases.status =" in sql and "catalog_foods.status =" in sql
    assert "catalog_aliases.locale =" in sql and "catalog_foods.locale =" in sql
    assert "catalog_aliases.normalizer_version =" in sql
    assert "catalog_foods.normalizer_version =" in sql
    assert "home_private" not in sql and "' OR 1=1 --" not in sql
    assert "home_private" in compiled.params.values()
    assert "UPDATE" not in sql and "INSERT" not in sql


def test_postgres_model_proposal_compiles_without_connection():
    for model in (CatalogCategory, CatalogFood, CatalogAlias):
        sql = str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))
        assert "CREATE TABLE catalog_" in sql
        assert "utf8mb4" not in sql and "BINARY" not in sql
    indexes = "\n".join(
        str(CreateIndex(i).compile(dialect=postgresql.dialect()))
        for i in CatalogAlias.__table__.indexes
    )
    assert "WHERE household_id IS NULL" in indexes


def test_seed_is_offline_draft_with_intentional_ambiguity():
    seed = SeedDraft.model_validate_json(SEED.read_text(encoding="utf-8"))
    assert seed.example_only is True
    assert len({a.food_id for a in seed.aliases if a.name == "青菜"}) == 2


@pytest.mark.parametrize("mutation", ["target", "duplicate", "category"])
def test_seed_rejects_dangling_or_duplicate_identities(mutation):
    data = json.loads(SEED.read_text(encoding="utf-8"))
    if mutation == "target":
        data["aliases"][0]["food_id"] = "missing"
    elif mutation == "category":
        data["foods"][0]["category_id"] = "missing"
    else:
        data["foods"].append(data["foods"][0])
    with pytest.raises(ValidationError):
        SeedDraft.model_validate(data)


def test_result_rejects_inconsistent_status():
    with pytest.raises(ValidationError):
        CatalogResult(query="番茄", normalized_name="番茄", status="matched", candidates=[])


def test_delivered_examples_validate_and_cover_all_outcomes():
    from app.core.protocol import Envelope

    data = json.loads((SEED.parent / "responses.example.json").read_text(encoding="utf-8"))
    statuses = set()
    for example in data["examples"]:
        envelope = Envelope[CatalogResult].model_validate(example["body"])
        if envelope.ok:
            statuses.add(envelope.data.status)
        else:
            assert envelope.data is None
            assert (
                envelope.error.code
                == {503: "UPSTREAM_UNAVAILABLE", 422: "VALIDATION_ERROR"}[example["http_status"]]
            )
    assert statuses == {"matched", "ambiguous", "unmatched"}
    cases = {e["case"]: e["body"]["data"] for e in data["examples"] if "case" in e}
    merged = CatalogResult.model_validate(cases["same_food_id_merge"])
    assert merged.status == "matched" and len(merged.candidates) == 1
    assert {e.kind for e in merged.candidates[0].evidence} == {
        "canonical",
        "global_alias",
        "household_alias",
    }
    conflict = CatalogResult.model_validate(cases["different_food_ids_ambiguous"])
    assert conflict.status == "ambiguous" and len(conflict.candidates) == 3
    assert {e.kind for c in conflict.candidates for e in c.evidence} == {
        "canonical",
        "global_alias",
        "household_alias",
    }


def test_sources_resolve_to_this_worktree():
    import app.catalog.schemas
    import app.catalog.service

    root = Path(__file__).resolve().parents[4]
    for module in (app.catalog.schemas, app.catalog.service):
        assert Path(module.__file__).resolve().is_relative_to(root)


def test_unwired_router_auth_validation_and_failure_envelope():
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(router)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "synthetic-request"
        return await call_next(request)

    def unauthenticated():
        raise AppError(401, "UNAUTHENTICATED", "请先登录")

    app.dependency_overrides[current_principal] = unauthenticated
    sessions, db = factory([row()])
    app.state.session_factory = sessions
    with TestClient(app) as client:
        path = "/api/v1/catalog/foods/resolve"
        assert client.get(path, params={"name": "番茄"}).status_code == 401
        db.execute.assert_not_called()
        app.dependency_overrides[current_principal] = lambda: SimpleNamespace(
            household_id="home_test"
        )
        assert (
            client.get(path, params={"name": "番茄", "household_id": "foreign"}).status_code == 422
        )
        assert client.get(path, params={"name": "\u3000"}).status_code == 422
        response = client.get(path, params={"name": "番茄"})
        assert response.json()["data"]["status"] == "matched"
        db.execute.side_effect = OperationalError("secret", {}, Exception("secret"))
        response = client.get(path, params={"name": "番茄"})
        assert response.status_code == 503
        assert response.json()["ok"] is False and response.json()["data"] is None
        assert "secret" not in response.text
