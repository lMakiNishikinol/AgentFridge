"""Offline graph inspection and recorded operations; never executes Alembic/SQL."""

import importlib.util
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects.postgresql import dialect
from sqlalchemy.schema import CreateTable, DropTable, conv
from sqlalchemy.types import TypeDecorator

from app.analysis_data.models import INTERNAL_TABLES
from app.core.config import BACKEND_ROOT
from app.db.base import Base


def recorded_revision():
    graph = ScriptDirectory.from_config(Config(str(BACKEND_ROOT / "alembic.ini")))
    revision = graph.get_revision("20261110_pg_0002")
    spec = importlib.util.spec_from_file_location("analysis_revision_under_test", revision.path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    metadata, drops = sa.MetaData(), []
    module.op = SimpleNamespace(
        f=conv,
        create_table=lambda name, *parts, **kw: sa.Table(name, metadata, *parts, **kw),
        drop_table=drops.append,
    )
    return graph, module, metadata, drops


def test_revision_has_one_business_head_and_expected_parent():
    graph, revision, _, _ = recorded_revision()
    # 20261206 夜间学习与 20261207–20261210 工具/回合两条链在 20261211_pg_0008 收口成单头，
    # 其后依次是聊天/库存/模型连接（0009）、菜谱快照（0010）、选项复核证据（0011）
    # 与探索配方实验区（0012）。
    assert graph.get_heads() == ["20261211_pg_0012"]
    assert graph.get_revision("20261211_pg_0012").down_revision == "20261211_pg_0011"
    assert graph.get_revision("20261211_pg_0011").down_revision == "20261211_pg_0010"
    assert graph.get_revision("20261211_pg_0010").down_revision == "20261211_pg_0009"
    assert graph.get_revision("20261211_pg_0009").down_revision == "20261211_pg_0008"
    assert graph.get_revision("20261211_pg_0008").down_revision == (
        "20261206_pg_0004",
        "20261210_pg_0007",
    )
    assert graph.get_revision("20261210_pg_0007").down_revision == "20261209_pg_0006"
    assert graph.get_revision("20261209_pg_0006").down_revision == "20261208_pg_0005"
    assert graph.get_revision("20261208_pg_0005").down_revision == "20261207_pg_0004"
    assert graph.get_revision("20261207_pg_0004").down_revision == "20261119_pg_0003"
    assert graph.get_revision("20261206_pg_0004").down_revision == "20261119_pg_0003"
    assert graph.get_revision("20261119_pg_0003").down_revision == "20261110_pg_0002"
    assert revision.down_revision == "20261109_pg_0001"
    assert len([r for r in graph.walk_revisions() if r.revision == revision.revision]) == 1


@pytest.mark.parametrize("model", INTERNAL_TABLES, ids=lambda m: m.__tablename__)
def test_frozen_migration_table_matches_registered_orm_and_compiles(model):
    _, revision, metadata, _ = recorded_revision()
    revision.upgrade()  # Recorder only: no Alembic context, connection or DDL execution.
    table = metadata.tables[model.__tablename__]
    expected = model.__table__
    pg = dialect()

    # PostgreSQL default TIMESTAMP precision is 6; explicit (6) is equivalent.
    def signature(column):
        kind = column.type
        if isinstance(kind, TypeDecorator):
            kind = kind.dialect_impl(pg).impl
        return (
            column.name,
            str(kind.compile(dialect=pg)).replace("TIMESTAMP(6)", "TIMESTAMP"),
            column.nullable,
        )

    assert [signature(c) for c in table.c] == [signature(c) for c in expected.c]
    assert list(table.primary_key.columns.keys()) == list(expected.primary_key.columns.keys())
    assert {c.name for c in table.constraints} == {c.name for c in expected.constraints}
    assert {(f.parent.name, f.target_fullname) for f in table.foreign_keys} == {
        (f.parent.name, f.target_fullname) for f in expected.foreign_keys
    }
    assert {str(c.sqltext) for c in table.constraints if isinstance(c, sa.CheckConstraint)} == {
        str(c.sqltext) for c in expected.constraints if isinstance(c, sa.CheckConstraint)
    }
    assert {
        tuple(c.columns.keys()) for c in table.constraints if isinstance(c, sa.UniqueConstraint)
    } == {
        tuple(c.columns.keys()) for c in expected.constraints if isinstance(c, sa.UniqueConstraint)
    }
    # Supply referenced baseline tables to the recorder metadata for FK compilation only.
    for name in ("households", "users", "jobs"):
        Base.metadata.tables[name].to_metadata(metadata)
    assert "CREATE TABLE analysis_" in str(CreateTable(table).compile(dialect=pg))
    assert "DROP TABLE analysis_" in str(DropTable(table).compile(dialect=pg))


def test_downgrade_reverses_creation_and_never_drops_baseline():
    _, revision, metadata, drops = recorded_revision()
    revision.upgrade()
    revision.downgrade()
    assert drops == list(reversed(metadata.tables))
    assert set(drops) == {m.__tablename__ for m in INTERNAL_TABLES}
