"""Typed relational snapshots for guarded local imports and post-import verification.

No legacy database driver is needed: the source export is a private JSON artifact.
The public report contains counts and digests only, never rows or credentials.
"""

import argparse
import base64
import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import JSON, Boolean, Date, LargeBinary, Numeric, null, select, text

from app.core.config import BACKEND_ROOT, Settings
from app.db.base import UTCDateTime
from app.db.models import migration_metadata
from app.db.session import create_database

FORMAT = "agentfridge-relational-snapshot-v1"
BUSINESS_METADATA = migration_metadata()


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def value_kind(column):
    kind = column.type
    for sql_type, name in [
        (UTCDateTime, "instant"),
        (JSON, "json"),
        (Boolean, "boolean"),
        (Numeric, "decimal"),
        (LargeBinary, "binary"),
        (Date, "date"),
    ]:
        if isinstance(kind, sql_type):
            return name
    return "scalar"


def encode_value(column, value, *, sql_null=False):
    if sql_null:
        return None
    kind = value_kind(column)
    if kind == "json":
        return {"json_value": value}
    if value is None:
        return None
    if kind == "instant":
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Snapshot instants must specify a timezone")
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if kind == "decimal":
        return format(Decimal(value).normalize(), "f")
    if kind == "date":
        return value.isoformat()
    if kind == "boolean":
        return bool(value)
    if kind == "binary":
        return base64.b64encode(value).decode("ascii")
    return value


def decode_value(column, value):
    if value is None:
        return null()  # Preserve SQL NULL, including JSON SQL NULL vs JSON null.
    kind = value_kind(column)
    if kind == "json":
        if not isinstance(value, dict) or set(value) != {"json_value"}:
            raise ValueError("JSON fields must explicitly distinguish SQL NULL from JSON null")
        return JSON.NULL if value["json_value"] is None else value["json_value"]
    if kind == "instant":
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Snapshot instants must specify a timezone")
        return parsed.astimezone(UTC)
    if kind == "decimal":
        parsed = Decimal(value)
        if not parsed.is_finite():
            raise ValueError("Nonfinite quantities are forbidden")
        return parsed
    if kind == "date":
        return date.fromisoformat(value)
    if kind == "boolean" and type(value) is not bool:
        raise ValueError("Boolean fields require true or false")
    if kind == "binary":
        return base64.b64decode(value, validate=True)
    return value


def table_packet(table, rows):
    ordered = sorted(rows, key=lambda row: canonical([row[c.name] for c in table.primary_key]))
    return {"columns": {c.name: value_kind(c) for c in table.columns}, "rows": ordered}


def capture(connection):
    tables = {}
    for table in BUSINESS_METADATA.sorted_tables:
        json_flags = [
            c.is_(None).label(f"__sql_null_{c.name}")
            for c in table.columns
            if value_kind(c) == "json"
        ]
        rows = []
        for row in connection.execute(select(table, *json_flags)).mappings():
            rows.append(
                {
                    c.name: encode_value(
                        c,
                        row[c.name],
                        sql_null=row.get(f"__sql_null_{c.name}", row[c.name] is None),
                    )
                    for c in table.columns
                }
            )
        tables[table.name] = table_packet(table, rows)
    return {"format": FORMAT, "tables": tables}


def validate(snapshot):
    if snapshot.get("format") != FORMAT or set(snapshot.get("tables", {})) != set(
        BUSINESS_METADATA.tables
    ):
        raise ValueError("Snapshot must contain exactly the registered business tables")
    for table in BUSINESS_METADATA.sorted_tables:
        packet = snapshot["tables"][table.name]
        if packet["columns"] != {c.name: value_kind(c) for c in table.columns}:
            raise ValueError(f"Snapshot schema mismatch: {table.name}")
        keys = set()
        for row in packet["rows"]:
            if set(row) != set(packet["columns"]):
                raise ValueError(f"Snapshot row has missing or extra columns: {table.name}")
            key = canonical([row[c.name] for c in table.primary_key])
            if key in keys:
                raise ValueError(f"Duplicate primary key in snapshot: {table.name}")
            keys.add(key)
            for column in table.columns:
                decode_value(column, row[column.name])
        # Canonical order makes the digest independent of source retrieval order.
        snapshot["tables"][table.name] = table_packet(table, packet["rows"])
    canonical(snapshot["tables"])


def digest(snapshot):
    return hashlib.sha256(canonical(snapshot["tables"]).encode()).hexdigest()


def summary(snapshot):
    return {
        "digest": digest(snapshot),
        "counts": {name: len(packet["rows"]) for name, packet in snapshot["tables"].items()},
    }


def apply_snapshot(connection, snapshot, expected_target_digest):
    validate(snapshot)
    quoted = ", ".join(
        connection.dialect.identifier_preparer.quote(t.name)
        for t in BUSINESS_METADATA.sorted_tables
    )
    connection.execute(text(f"LOCK TABLE {quoted}, alembic_version IN ACCESS EXCLUSIVE MODE"))
    expected_head = ScriptDirectory.from_config(
        Config(str(BACKEND_ROOT / "alembic.ini"))
    ).get_current_head()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != expected_head:
        raise ValueError("Apply PostgreSQL schema migrations before importing")
    before = capture(connection)
    if digest(before) != expected_target_digest:
        raise ValueError("Target changed since backup; import refused without modifying rows")
    for table in reversed(BUSINESS_METADATA.sorted_tables):
        connection.execute(table.delete())
    for table in BUSINESS_METADATA.sorted_tables:
        for row in snapshot["tables"][table.name]["rows"]:
            connection.execute(
                table.insert().values(
                    **{c.name: decode_value(c, row[c.name]) for c in table.columns}
                )
            )
    after = capture(connection)
    if digest(after) != digest(snapshot):
        raise ValueError("Imported data differs from snapshot; rolling back the entire import")
    return {"before": summary(before), "after": summary(after), "verified": True}


def main():
    parser = argparse.ArgumentParser(
        description="Inspect, verify, or import a private relational snapshot"
    )
    parser.add_argument("action", choices=["inspect", "verify", "import"])
    parser.add_argument("--database", choices=["development", "test"], default="development")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--expected-target-digest")
    args = parser.parse_args()
    settings = Settings()
    if settings.env == "production":
        parser.error("This local cutover helper refuses production configuration")
    if args.database == "test":
        if settings.test_database_url is None:
            parser.error("No isolated test database is configured")
        from sqlalchemy.engine import make_url

        if not (make_url(settings.test_database_url.get_secret_value()).database or "").endswith(
            "_test"
        ):
            parser.error("Test database name must end in _test")
        settings = settings.model_copy(update={"database_url": settings.test_database_url})
    if args.action != "inspect" and args.snapshot is None:
        parser.error("--snapshot is required")
    if args.action == "import" and not args.expected_target_digest:
        parser.error("Import requires the exact target digest recorded after backup")
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8")) if args.snapshot else None
    if snapshot is not None:
        validate(snapshot)
    engine, _ = create_database(settings)
    try:
        with (
            engine.connect().execution_options(isolation_level="READ COMMITTED") as connection,
            connection.begin(),
        ):
            if args.action == "import":
                result = apply_snapshot(connection, snapshot, args.expected_target_digest)
            else:
                current = capture(connection)
                result = summary(current)
                if args.action == "verify":
                    if digest(current) != digest(snapshot):
                        raise ValueError("Database differs from the expected snapshot")
                    result["verified"] = True
        print(json.dumps(result, ensure_ascii=False))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
