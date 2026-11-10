"""Offline SQL construction/compilation and local input contracts. Never executes SQL."""

import ast
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import dialect
from sqlalchemy.schema import CreateTable

from app.analysis_data.models import INTERNAL_TABLES, AnalysisSourceVersion
from app.analysis_data.repository import Repository
from app.analysis_data.schemas import Binding, ExpectedVersions, FrozenInput, canonical_digest


def test_all_ten_unregistered_models_compile_as_postgresql():
    statements = [
        str(CreateTable(model.__table__).compile(dialect=dialect())) for model in INTERNAL_TABLES
    ]
    assert len(statements) == 10
    assert all("CREATE TABLE analysis_" in sql for sql in statements)
    assert "JSONB" in "\n".join(statements)
    # Delivered UTCDateTime currently renders TIMESTAMP WITH TIME ZONE; PostgreSQL's
    # default timestamp precision is six. Do not change A's Base to satisfy a string test.
    assert "TIMESTAMP WITH TIME ZONE" in "\n".join(statements)
    assert 'COLLATE "C"' in "\n".join(statements)
    assert "FOREIGN KEY(household_id, result_ref)" in "\n".join(statements)
    assert AnalysisSourceVersion.__table__.c.version.type.__class__.__name__ == "JSONB"
    assert "version_key" in AnalysisSourceVersion.__table__.primary_key.columns


@pytest.mark.parametrize("version", [0, 1])
def test_pointer_statement_has_clock_cas_and_no_sql_execution(view_v2, version):
    binding = Binding.model_validate(view_v2["manifest"]["binding"])
    expected = ExpectedVersions(
        execution_generation=2, lease_generation=3, authority_ref="grant", authority_revision=6
    )
    statement = Repository.pointer_statement(
        binding, expected, "result", version, datetime.fromisoformat("2026-11-09T08:02:00+00:00")
    )
    sql = str(statement.compile(dialect=dialect()))
    assert "clock_timestamp()" in sql
    assert "RETURNING analysis_current_publications.pointer_version" in sql
    if version == 0:
        assert "ON CONFLICT" in sql and "DO NOTHING" in sql
    else:
        for field in (
            "pointer_version",
            "input_version",
            "execution_generation",
            "authority_revision",
        ):
            assert field in sql


def test_repository_requires_caller_owned_transaction():
    db = Mock()
    db.in_transaction.return_value = False
    with pytest.raises(RuntimeError, match="Caller must begin"):
        Repository(db)
    db.commit.assert_not_called()
    db.begin.assert_not_called()


def test_historical_result_query_is_household_scoped_without_sql_execution():
    db = Mock()
    db.in_transaction.return_value = True
    Repository(db).result("home", "snapshot")
    statement = db.scalar.call_args.args[0]
    compiled = statement.compile(dialect=dialect())
    assert "analysis_results.household_id =" in str(compiled)
    assert "analysis_results.id =" in str(compiled)
    assert set(compiled.params.values()) == {"home", "snapshot"}
    db.commit.assert_not_called()


def test_internal_module_never_owns_transactions_or_database_connections():
    root = Path(__file__).resolve().parents[2] / "app/analysis_data"
    forbidden = {"commit", "rollback", "begin", "begin_nested", "create_engine", "create_all"}
    for file in root.glob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                assert name not in forbidden, (file, name)


def test_no_public_registration_or_alembic_revision_changed():
    root = Path(__file__).resolve().parents[2]
    assert "analysis_data" not in (root / "app/db/models.py").read_text(encoding="utf-8")
    assert "analysis_data" not in (root / "app/application.py").read_text(encoding="utf-8")


def test_provided_fields_are_not_inferred_from_normalized_nulls():
    obj = FrozenInput(
        raw_input={"opened": None, "confirmed_leftover": False},
        provided_fields=["confirmed_leftover"],
        effective_input={"confirmed_leftover": False},
        as_of="2026-11-09T08:00:00Z",
        raw_provenance="ingress_capture",
    )
    assert obj.provided_fields == ["confirmed_leftover"]
    assert obj.raw_input["opened"] is None


def test_legacy_normalized_input_cannot_claim_original_field_presence():
    with pytest.raises(ValidationError):
        FrozenInput(
            raw_input={"opened": None},
            provided_fields=["opened"],
            effective_input={},
            as_of="2026-11-09T08:00:00Z",
            raw_provenance="normalized_legacy",
        )


def test_measurements_preserve_lexical_decimal_and_real_zero():
    frozen = FrozenInput(
        raw_input={"weight_g": "250.00000000"},
        provided_fields=["weight_g"],
        effective_input={"weight_g": "250.00000000", "quantity": "0"},
        as_of="2026-11-09T08:00:00Z",
        raw_provenance="ingress_capture",
    )
    assert frozen.effective_input["weight_g"] == "250.00000000"
    assert canonical_digest({"value": "0"}) != canonical_digest({"value": None})
    assert canonical_digest({"value": "1.00"}) != canonical_digest({"value": "1"})


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_nonfinite_metadata_rejected(value):
    with pytest.raises(ValueError):
        canonical_digest({"score": value})


def test_actual_import_locations_match_isolated_worktree():
    import fridge_bridge

    import app.analysis_data.schemas

    root = Path(__file__).resolve().parents[4]
    assert Path(app.analysis_data.schemas.__file__).resolve().is_relative_to(root)
    assert Path(fridge_bridge.__file__).resolve().is_relative_to(root)


@pytest.mark.parametrize("version,expected_key", [(1, "1"), ("1", '"1"')])
def test_reference_sql_uses_tenant_and_type_preserving_version_key(version, expected_key):
    from app.analysis_data.schemas import ManifestRef

    db = Mock()
    db.in_transaction.return_value = True
    repo = Repository(db)
    repo.reference(
        "home",
        ManifestRef(kind="nutrition_record", id="record", version=version, content_digest="0" * 64),
    )
    statement = db.scalar.call_args.args[0]
    compiled = statement.compile(dialect=dialect())
    assert expected_key in compiled.params.values()
    assert "home" in compiled.params.values()
    assert "version_key" in str(compiled) and "FOR UPDATE" in str(compiled)
    db.commit.assert_not_called()


def test_raw_measurement_float_rejected_instead_of_reencoded_as_decimal():
    with pytest.raises(ValidationError):
        FrozenInput(
            raw_input={"weight_g": 250.1},
            provided_fields=["weight_g"],
            effective_input={"weight_g": "250.1"},
            as_of="2026-11-09T08:00:00Z",
            raw_provenance="ingress_capture",
        )


def test_invalid_effective_as_of_is_a_structured_validation_failure():
    with pytest.raises(ValidationError):
        FrozenInput(
            raw_input={},
            provided_fields=[],
            effective_input={"as_of": 123},
            as_of="2026-11-09T08:00:00Z",
            raw_provenance="ingress_capture",
        )
