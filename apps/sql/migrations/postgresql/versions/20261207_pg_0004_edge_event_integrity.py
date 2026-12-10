"""设备事件版本守卫、原始帧引用与媒体记录。

event_version 是幂等回执与人工补录共用的版本事实：入库为 0，人工确认时加 1。
received_edge_frames 保存已接受裁剪图的原始帧引用；
edge_event_media 把签发出去的 media_ref 与已校验摘要绑定（字节仍只存一份）。
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision = "20261207_pg_0004"
down_revision = "20261119_pg_0003"
branch_labels = None
depends_on = None


def upgrade():
    identifier = sa.String(64, collation="C")
    timestamp = TIMESTAMP(timezone=True, precision=6)
    op.add_column(
        "received_edge_events",
        sa.Column("event_version", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_received_edge_events_event_version_nonnegative"),
        "received_edge_events",
        "event_version >= 0",
    )
    op.create_table(
        "received_edge_frames",
        sa.Column("id", identifier, primary_key=True),
        sa.Column("household_id", identifier, sa.ForeignKey("households.id"), nullable=False),
        sa.Column(
            "receipt_id", identifier, sa.ForeignKey("received_edge_events.id"), nullable=False
        ),
        sa.Column("frame_id", identifier, nullable=False),
        sa.Column("source_frame_id", identifier),
        sa.Column("media_type", sa.String(32), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("captured_at", timestamp, nullable=False),
        sa.Column("created_at", timestamp, nullable=False),
        sa.UniqueConstraint("receipt_id", "frame_id"),
    )
    op.create_index(
        "ix_received_edge_frames_household_id", "received_edge_frames", ["household_id"]
    )
    op.create_index("ix_received_edge_frames_receipt_id", "received_edge_frames", ["receipt_id"])
    op.create_table(
        "edge_event_media",
        sa.Column("id", identifier, primary_key=True),
        sa.Column("household_id", identifier, sa.ForeignKey("households.id"), nullable=False),
        sa.Column(
            "receipt_id",
            identifier,
            sa.ForeignKey("received_edge_events.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("frame_id", identifier, nullable=False),
        sa.Column("media_type", sa.String(32), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("created_at", timestamp, nullable=False),
    )
    op.create_index("ix_edge_event_media_household_id", "edge_event_media", ["household_id"])


def downgrade():
    op.drop_index("ix_edge_event_media_household_id", table_name="edge_event_media")
    op.drop_table("edge_event_media")
    op.drop_index("ix_received_edge_frames_receipt_id", table_name="received_edge_frames")
    op.drop_index("ix_received_edge_frames_household_id", table_name="received_edge_frames")
    op.drop_table("received_edge_frames")
    op.drop_constraint(
        op.f("ck_received_edge_events_event_version_nonnegative"),
        "received_edge_events",
        type_="check",
    )
    op.drop_column("received_edge_events", "event_version")
