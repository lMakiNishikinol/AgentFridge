"""Allow chat rounds to record terminal worker failures."""

from alembic import op

revision = "20261214_pg_0013"
down_revision = "20261211_pg_0012"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(op.f("ck_chat_rounds_state"), "chat_rounds", type_="check")
    op.create_check_constraint(
        op.f("ck_chat_rounds_state"),
        "chat_rounds",
        "state IN ('queued','waiting_user','applied','replied','superseded','failed')",
    )


def downgrade():
    op.drop_constraint(op.f("ck_chat_rounds_state"), "chat_rounds", type_="check")
    op.create_check_constraint(
        op.f("ck_chat_rounds_state"),
        "chat_rounds",
        "state IN ('queued','waiting_user','applied','replied','superseded')",
    )
