"""Persist observed meals and the internal ⑤ learning version and receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision = "20261206_pg_0004"
down_revision = "20261119_pg_0003"
branch_labels = None
depends_on = None


def upgrade():
    identity = sa.String(64, collation="C")
    timestamp = TIMESTAMP(timezone=True, precision=6)

    def household(*, primary_key=False):
        return sa.Column(
            "household_id",
            identity,
            sa.ForeignKey("households.id"),
            primary_key=primary_key,
            nullable=False,
        )

    op.create_table(
        "meal_occasions",
        sa.Column("id", identity, primary_key=True),
        household(),
        sa.Column("recipe_id", identity, sa.ForeignKey("recipe_history.id")),
        sa.Column("setting", sa.String(12), nullable=False),
        sa.Column("occurred_on", sa.Date),
        sa.Column("preparation_id", identity),
        sa.Column("actual_recipe", sa.JSON),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("deleted_at", timestamp),
    )
    op.create_table(
        "night_evidence_revisions",
        household(primary_key=True),
        sa.Column("cursor", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("record_id", identity, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("record", sa.JSON),
        sa.UniqueConstraint("household_id", "record_id", "revision"),
    )
    op.create_table(
        "night_learning_states",
        household(primary_key=True),
        sa.Column("source_cursor", sa.BigInteger, nullable=False),
        sa.Column("consumed_cursor", sa.BigInteger, nullable=False),
        sa.Column("learning_version", sa.Integer, nullable=False),
        sa.Column("projected_on", sa.Date),
        sa.Column("view", sa.JSON, nullable=False),
        sa.Column("reviewed", sa.JSON, nullable=False),
        sa.Column("withdrawals", sa.JSON, nullable=False),
    )
    op.create_table(
        "night_learning_batches",
        sa.Column("id", identity, primary_key=True),
        household(),
        sa.Column("snapshot_ref", identity, unique=True, nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("reviewed_result", sa.JSON),
        sa.Column("command", sa.JSON),
        sa.Column("expires_at", timestamp, nullable=False),
    )
    op.create_table(
        "night_learning_operations",
        sa.Column("id", identity, primary_key=True),
        household(),
        sa.Column(
            "batch_id",
            identity,
            sa.ForeignKey("night_learning_batches.id"),
            unique=True,
            nullable=False,
        ),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("receipt", sa.JSON, nullable=False),
    )
    op.create_table(
        "night_planning_contexts",
        sa.Column("id", identity, primary_key=True),
        household(),
        sa.Column("task_id", identity, nullable=False),
        sa.Column("principal_id", identity, nullable=False),
        sa.Column("scope", sa.JSON, nullable=False),
        sa.Column("evidence_context", sa.JSON, nullable=False),
        sa.Column("expires_at", timestamp, nullable=False),
    )


def downgrade():
    op.drop_table("night_planning_contexts")
    op.drop_table("night_learning_operations")
    op.drop_table("night_learning_batches")
    op.drop_table("night_learning_states")
    op.drop_table("night_evidence_revisions")
    op.drop_table("meal_occasions")
