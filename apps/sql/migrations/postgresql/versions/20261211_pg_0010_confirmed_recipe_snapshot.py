"""保存 W11 用户明确选择的完整菜谱快照。"""

import sqlalchemy as sa
from alembic import op

revision = "20261211_pg_0010"
down_revision = "20261211_pg_0009"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("recipe_history", "name", type_=sa.String(255), existing_type=sa.String(100))
    op.add_column(
        "chat_rounds", sa.Column("context_id", sa.String(64, collation="C"), nullable=True)
    )
    op.add_column("recipe_history", sa.Column("proposal_snapshot", sa.JSON(), nullable=True))


def downgrade():
    op.alter_column("recipe_history", "name", type_=sa.String(100), existing_type=sa.String(255))
    op.drop_column("chat_rounds", "context_id")
    op.drop_column("recipe_history", "proposal_snapshot")
