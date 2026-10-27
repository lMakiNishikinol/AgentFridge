"""Match database enum constraints to the API's exact lowercase values.

The original revision is immutable. Existing noncanonical rows require explicit
repair before upgrade; this migration never rewrites business data. MySQL DDL
commits per table, so each CHECK replacement uses a single atomic ALTER statement.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261027_0002"
down_revision = "20261027_0001"
branch_labels = None
depends_on = None

ENUM_CHECKS = (
    (
        "food_lots",
        "category",
        "ck_food_lots_category_valid",
        "'fresh','leftover','snack','unknown'",
    ),
    (
        "jobs",
        "state",
        "ck_jobs_state_valid",
        "'queued','running','waiting_user','retryable','succeeded','failed'",
    ),
)


def upgrade():
    if op.get_context().as_sql:
        raise RuntimeError("Enum migration requires online validation of existing rows")
    connection = op.get_bind()
    invalid = []
    # Inspect BOTH tables before issuing any DDL; do not partially tighten a dirty database.
    for table, column, _constraint, allowed in ENUM_CHECKS:
        count = connection.scalar(
            sa.text(
                f"SELECT COUNT(*) FROM `{table}` "
                f"WHERE NOT (CAST(`{column}` AS BINARY) IN ({allowed}))"
            )
        )
        if count:
            invalid.append(f"{table}.{column}: {count} noncanonical row(s)")
    if invalid:
        raise RuntimeError(
            "Enum migration refused: "
            + "; ".join(invalid)
            + ". Review and repair these rows explicitly, then retry; no data was rewritten."
        )
    for table, column, constraint, allowed in ENUM_CHECKS:
        op.execute(
            f"ALTER TABLE `{table}` DROP CHECK `{constraint}`, "
            f"ADD CONSTRAINT `{constraint}` CHECK (CAST(`{column}` AS BINARY) IN ({allowed}))"
        )


def downgrade():
    # Restores the previous comparison semantics; no tables or rows are removed.
    for table, column, constraint, allowed in ENUM_CHECKS:
        op.execute(
            f"ALTER TABLE `{table}` DROP CHECK `{constraint}`, "
            f"ADD CONSTRAINT `{constraint}` CHECK (`{column}` IN ({allowed}))"
        )
