"""按选项持久化 T04 合格集合与 T05 通过集合。"""

import sqlalchemy as sa
from alembic import op

revision = "20261211_pg_0011"
down_revision = "20261211_pg_0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("bridge_proposals", sa.Column("eligible_option_ids", sa.JSON(), nullable=True))
    op.add_column(
        "bridge_proposal_reviews", sa.Column("approved_option_ids", sa.JSON(), nullable=True)
    )


def downgrade():
    op.drop_column("bridge_proposal_reviews", "approved_option_ids")
    op.drop_column("bridge_proposals", "eligible_option_ids")
