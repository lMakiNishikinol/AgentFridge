"""本地 business 下行通道（T01—T07）的幂等与提案存储。

connector 只需要 `bridge_tool_operations` 才能按 operation_id 对账；提案草稿（T02）、
复核记录（T05）与画像写回批次（T07）不在既有 34 张业务表内，因此本迁移一并补齐。
授权注册（bridge_contexts／bridge_grant_bindings）、回执（tool_execution_receipts）与
outbox 仍属未批准草案，不在本迁移建表。

Revision ID: 20261209_pg_0006
Revises: 20261208_pg_0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision = "20261209_pg_0006"
down_revision = "20261208_pg_0005"
branch_labels = None
depends_on = None


def _instant():
    return TIMESTAMP(timezone=True, precision=6)


def upgrade():
    identifier = sa.String(64, collation="C")

    # 写工具幂等账本：唯一约束是本地 operation_id 语义的唯一权威。
    op.create_table(
        "bridge_tool_operations",
        sa.Column("id", identifier, nullable=False),
        sa.Column("household_id", identifier, nullable=False),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column("operation_id", identifier, nullable=False),
        sa.Column("payload_hash", identifier, nullable=False),
        sa.Column("result_data", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_bridge_tool_operations_household_id_households"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bridge_tool_operations")),
        sa.UniqueConstraint(
            "household_id", "tool", "operation_id", name="uq_bridge_tool_operation"
        ),
    )

    op.create_table(
        "bridge_proposals",
        sa.Column("id", identifier, nullable=False),
        sa.Column("household_id", identifier, nullable=False),
        sa.Column("context_id", identifier, nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("expected_versions", sa.JSON(), nullable=False),
        sa.Column("payload_hash", identifier, nullable=False),
        sa.Column("proposal_version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("hard_ok", sa.Boolean(), nullable=True),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column("expires_at", _instant(), nullable=False),
        sa.Column("created_at", _instant(), nullable=False),
        sa.Column("updated_at", _instant(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('meal','health','profile_inference')", name=op.f("ck_bridge_proposals_kind")
        ),
        sa.CheckConstraint(
            "state IN ('draft','needs_input','reviewed','confirmed','rejected','expired')",
            name=op.f("ck_bridge_proposals_state"),
        ),
        sa.CheckConstraint(
            "review_status IN ('not_required','passed','blocked','need_input','failed')",
            name=op.f("ck_bridge_proposals_review_status"),
        ),
        sa.CheckConstraint(
            "proposal_version >= 1", name=op.f("ck_bridge_proposals_proposal_version")
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_bridge_proposals_household_id_households"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bridge_proposals")),
    )
    op.create_index(
        op.f("ix_bridge_proposals_household_id"), "bridge_proposals", ["household_id"], unique=False
    )

    op.create_table(
        "bridge_proposal_reviews",
        sa.Column("id", identifier, nullable=False),
        sa.Column("household_id", identifier, nullable=False),
        sa.Column("proposal_id", identifier, nullable=False),
        sa.Column("context_id", identifier, nullable=False),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column("semantic_ok", sa.Boolean(), nullable=False),
        sa.Column("issues", sa.JSON(), nullable=False),
        sa.Column("expected_proposal_version", sa.Integer(), nullable=False),
        sa.Column("payload_hash", identifier, nullable=False),
        sa.Column("reviewed_at", _instant(), nullable=False),
        sa.CheckConstraint(
            "review_status IN ('passed','blocked','need_input','failed')",
            name=op.f("ck_bridge_proposal_reviews_review_status"),
        ),
        sa.CheckConstraint(
            "expected_proposal_version >= 1",
            name=op.f("ck_bridge_proposal_reviews_proposal_version"),
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_bridge_proposal_reviews_household_id_households"),
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"],
            ["bridge_proposals.id"],
            name=op.f("fk_bridge_proposal_reviews_proposal_id_bridge_proposals"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bridge_proposal_reviews")),
    )
    op.create_index(
        op.f("ix_bridge_proposal_reviews_proposal_id"),
        "bridge_proposal_reviews",
        ["proposal_id"],
        unique=False,
    )

    op.create_table(
        "bridge_profile_commits",
        sa.Column("id", identifier, nullable=False),
        sa.Column("household_id", identifier, nullable=False),
        sa.Column("batch_id", identifier, nullable=False),
        sa.Column("proposal_id", identifier, nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("committed_at", _instant(), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('changed','no_change')", name=op.f("ck_bridge_profile_commits_outcome")
        ),
        sa.CheckConstraint(
            "profile_version >= 0", name=op.f("ck_bridge_profile_commits_profile_version")
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_bridge_profile_commits_household_id_households"),
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"],
            ["bridge_proposals.id"],
            name=op.f("fk_bridge_profile_commits_proposal_id_bridge_proposals"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bridge_profile_commits")),
        sa.UniqueConstraint(
            "household_id", "batch_id", name="uq_bridge_profile_commit_batch"
        ),
    )
    op.create_index(
        op.f("ix_bridge_profile_commits_proposal_id"),
        "bridge_profile_commits",
        ["proposal_id"],
        unique=False,
    )


def downgrade():
    op.drop_index(
        op.f("ix_bridge_profile_commits_proposal_id"), table_name="bridge_profile_commits"
    )
    op.drop_table("bridge_profile_commits")
    op.drop_index(
        op.f("ix_bridge_proposal_reviews_proposal_id"), table_name="bridge_proposal_reviews"
    )
    op.drop_table("bridge_proposal_reviews")
    op.drop_index(op.f("ix_bridge_proposals_household_id"), table_name="bridge_proposals")
    op.drop_table("bridge_proposals")
    op.drop_table("bridge_tool_operations")
