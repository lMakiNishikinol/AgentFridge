"""Chat history reads and explicit versioned pin state; no cloud runtime or generated data.

Revision ID: 20261028_0004
Revises: 20261028_0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261028_0004"
down_revision = "20261028_0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_conversations",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("route_id", sa.String(length=8, collation="utf8mb4_bin"), nullable=False),
        sa.Column("agent", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("pinned", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("last_task_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.CheckConstraint(
            "CAST(agent AS BINARY) IN ('main','health')",
            name=op.f("ck_chat_conversations_agent_valid"),
        ),
        sa.CheckConstraint("version >= 0", name=op.f("ck_chat_conversations_version_nonnegative")),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_chat_conversations_household_id_households"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_conversations")),
        sa.UniqueConstraint("household_id", "agent", "route_id", name="uq_chat_route"),
    )
    op.create_index(
        "ix_chat_conversations_household_id_id",
        "chat_conversations",
        ["household_id", "id"],
        unique=False,
    )
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("conversation_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("task_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.CheckConstraint(
            "CAST(role AS BINARY) IN ('user','assistant')", name=op.f("ck_chat_messages_role_valid")
        ),
        sa.CheckConstraint("sequence >= 0", name=op.f("ck_chat_messages_sequence_nonnegative")),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["chat_conversations.id"],
            name=op.f("fk_chat_messages_conversation_id_chat_conversations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_messages")),
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_chat_message_sequence"),
        sa.UniqueConstraint("conversation_id", "task_id", "role", name="uq_chat_message_task_role"),
    )


def downgrade():
    op.drop_table("chat_messages")
    op.drop_table("chat_conversations")
