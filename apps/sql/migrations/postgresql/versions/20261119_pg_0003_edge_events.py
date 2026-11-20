"""Durable W04 device credentials and single-image receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision = "20261119_pg_0003"
down_revision = "20261110_pg_0002"
branch_labels = None
depends_on = None


def upgrade():
    identifier = sa.String(64, collation="C")
    timestamp = TIMESTAMP(timezone=True, precision=6)
    op.create_table(
        "edge_devices",
        sa.Column("id", identifier, primary_key=True),
        sa.Column("household_id", identifier, sa.ForeignKey("households.id"), nullable=False),
        sa.Column("token_digest", sa.String(64), unique=True),
        sa.Column("created_at", timestamp, nullable=False),
    )
    op.create_index("ix_edge_devices_household_id", "edge_devices", ["household_id"])
    op.create_table(
        "received_edge_events",
        sa.Column("id", identifier, primary_key=True),
        sa.Column("device_id", identifier, sa.ForeignKey("edge_devices.id"), nullable=False),
        sa.Column("household_id", identifier, sa.ForeignKey("households.id"), nullable=False),
        sa.Column("event_id", identifier, nullable=False),
        sa.Column("task_id", identifier, sa.ForeignKey("jobs.id"), nullable=False, unique=True),
        sa.Column("idempotency_key", sa.String(128, collation="C"), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("source", sa.JSON()),
        sa.Column("crop", sa.LargeBinary(), nullable=False),
        sa.Column("processing_result", sa.JSON()),
        sa.Column("resolution", sa.JSON()),
        sa.Column("received_at", timestamp, nullable=False),
        sa.UniqueConstraint("household_id", "event_id"),
        sa.UniqueConstraint("device_id", "idempotency_key",
                            name="uq_received_edge_events_device_key"),
    )
    op.create_index(
        "ix_received_edge_events_household_id", "received_edge_events", ["household_id"]
    )


def downgrade():
    op.drop_table("received_edge_events")
    op.drop_table("edge_devices")
