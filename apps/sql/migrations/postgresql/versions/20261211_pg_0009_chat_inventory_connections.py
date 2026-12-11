"""聊天分类与回收站、库存移除、模型连接设置。"""

import sqlalchemy as sa
from alembic import op

revision = "20261211_pg_0009"
down_revision = "20261211_pg_0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_folders",
        sa.Column("id", sa.String(64, collation="C"), primary_key=True),
        sa.Column(
            "household_id",
            sa.String(64, collation="C"),
            sa.ForeignKey("households.id"),
            nullable=False,
        ),
        sa.Column("name", sa.String(80), nullable=False),
    )
    op.create_index("ix_chat_folders_household_id", "chat_folders", ["household_id"])
    op.add_column("chat_conversations", sa.Column("folder_id", sa.String(64, collation="C")))
    op.create_foreign_key(
        "fk_chat_folder", "chat_conversations", "chat_folders", ["folder_id"], ["id"]
    )
    op.add_column(
        "chat_conversations",
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("chat_conversations", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.add_column("food_lots", sa.Column("removed_at", sa.DateTime(timezone=True)))
    op.add_column(
        "model_settings", sa.Column("connections", sa.JSON(), nullable=False, server_default="{}")
    )


def downgrade():
    op.drop_column("model_settings", "connections")
    op.drop_column("food_lots", "removed_at")
    op.drop_column("chat_conversations", "deleted_at")
    op.drop_column("chat_conversations", "archived")
    op.drop_constraint("fk_chat_folder", "chat_conversations", type_="foreignkey")
    op.drop_column("chat_conversations", "folder_id")
    op.drop_table("chat_folders")
