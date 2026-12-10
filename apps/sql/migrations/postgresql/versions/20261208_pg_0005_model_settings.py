"""模型配置单行表：三列可空，NULL 表示未覆盖并回落到 AF_DEFAULT_* 默认值。

表按单家庭单冰箱 MVP 只保留一行（主键固定为 'default'），不预写初始行：
没有行与三个 NULL 都表示"全部使用环境默认值"。

Revision ID: 20261208_pg_0005
Revises: 20261207_pg_0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision = "20261208_pg_0005"
down_revision = "20261207_pg_0004"
branch_labels = None
depends_on = None


def upgrade():
    identifier = sa.String(64, collation="C")
    op.create_table(
        "model_settings",
        sa.Column("id", identifier, nullable=False),
        sa.Column("vision_model", sa.String(length=128), nullable=True),
        sa.Column("chat_model", sa.String(length=128), nullable=True),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column("updated_at", TIMESTAMP(timezone=True, precision=6), nullable=False),
        sa.Column("updated_by", identifier, nullable=False),
        sa.CheckConstraint("id = 'default'", name=op.f("ck_model_settings_singleton")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_settings")),
    )


def downgrade():
    op.drop_table("model_settings")
