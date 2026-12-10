"""W08 逐轮持久受理、R02 调用登记与 worker 租约代次。

- `households.input_version`：家庭当前输入版本的真实列，取代 chat 侧的派生口径；
- `jobs.lease_generation`：worker 每次认领取得的新代次，旧代次回执不再采纳；
- `chat_rounds`：一次 W08 提交回合（等待回合、幂等身份、请求摘要、输入版本）；
- `job_invocations`：发起外部调用前登记的调用与 checkpoint，跨重启复用同一标识；
- `chat_messages.request_id`：按回合身份去重，替换"按任务和角色唯一"的旧约束。

Revision ID: 20261210_pg_0007
Revises: 20261209_pg_0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision = "20261210_pg_0007"
down_revision = "20261209_pg_0006"
branch_labels = None
depends_on = None


def _instant():
    return TIMESTAMP(timezone=True, precision=6)


def upgrade():
    identifier = sa.String(64, collation="C")
    request_id = sa.String(128, collation="C")

    op.add_column(
        "households",
        sa.Column("input_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        op.f("ck_households_input_version_nonnegative"),
        "households",
        "input_version >= 0",
    )
    op.add_column(
        "jobs",
        sa.Column("lease_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        op.f("ck_jobs_lease_generation_nonnegative"), "jobs", "lease_generation >= 0"
    )

    op.add_column("chat_messages", sa.Column("request_id", request_id, nullable=True))
    op.drop_constraint("uq_chat_message_task_role", "chat_messages", type_="unique")
    op.create_unique_constraint(
        "uq_chat_message_round_role",
        "chat_messages",
        ["conversation_id", "request_id", "role"],
    )

    op.create_table(
        "job_invocations",
        sa.Column("id", identifier, nullable=False),
        sa.Column("household_id", identifier, nullable=False),
        sa.Column("task_id", identifier, nullable=False),
        sa.Column("conversation_id", identifier, nullable=True),
        sa.Column("request_id", request_id, nullable=False),
        sa.Column("checkpoint_id", identifier, nullable=False),
        sa.Column("input_version", sa.Integer(), nullable=False),
        sa.Column("execution_generation", sa.Integer(), nullable=False),
        sa.Column("lease_generation", sa.Integer(), nullable=False),
        sa.Column("lease_until", _instant(), nullable=False),
        sa.Column("execution_not_after", _instant(), nullable=True),
        sa.Column("reply_deadline_at", _instant(), nullable=True),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("result_digest", sa.String(length=64), nullable=True),
        sa.Column("response", sa.JSON(), nullable=True),
        sa.Column("created_at", _instant(), nullable=False),
        sa.Column("applied_at", _instant(), nullable=True),
        sa.CheckConstraint(
            "state IN ('claimed','applied','outcome_unknown')",
            name=op.f("ck_job_invocations_state"),
        ),
        sa.CheckConstraint(
            "input_version >= 0 AND execution_generation >= 1 AND lease_generation >= 1",
            name=op.f("ck_job_invocations_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_job_invocations_household_id_households"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["jobs.id"], name=op.f("fk_job_invocations_task_id_jobs")
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["chat_conversations.id"],
            name=op.f("fk_job_invocations_conversation_id_chat_conversations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_invocations")),
    )
    op.create_index(op.f("ix_job_invocations_task_id"), "job_invocations", ["task_id"])
    op.create_index(op.f("ix_job_invocations_request_id"), "job_invocations", ["request_id"])
    op.create_index(op.f("ix_job_invocations_state"), "job_invocations", ["state"])

    op.create_table(
        "chat_rounds",
        sa.Column("request_id", request_id, nullable=False),
        sa.Column("household_id", identifier, nullable=False),
        sa.Column("conversation_id", identifier, nullable=False),
        sa.Column("invocation_id", identifier, nullable=False),
        sa.Column("task_id", identifier, nullable=False),
        sa.Column("thread_id", identifier, nullable=False),
        sa.Column("request_text", sa.Text(), nullable=False),
        sa.Column("reply_to_request_id", request_id, nullable=True),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column("operation_identity", sa.String(length=64, collation="C"), nullable=False),
        sa.Column("input_version", sa.Integer(), nullable=False),
        sa.Column("conversation_version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("reply_deadline_at", _instant(), nullable=False),
        sa.Column("created_at", _instant(), nullable=False),
        sa.Column("consumed_at", _instant(), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued','waiting_user','applied','replied','superseded')",
            name=op.f("ck_chat_rounds_state"),
        ),
        sa.CheckConstraint(
            "input_version >= 0 AND conversation_version >= 0",
            name=op.f("ck_chat_rounds_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_chat_rounds_household_id_households"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["chat_conversations.id"],
            name=op.f("fk_chat_rounds_conversation_id_chat_conversations"),
        ),
        sa.ForeignKeyConstraint(
            ["invocation_id"],
            ["job_invocations.id"],
            name=op.f("fk_chat_rounds_invocation_id_job_invocations"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["jobs.id"], name=op.f("fk_chat_rounds_task_id_jobs")
        ),
        sa.PrimaryKeyConstraint("request_id", name=op.f("pk_chat_rounds")),
        sa.UniqueConstraint("invocation_id", name="uq_chat_rounds_invocation_id"),
        sa.UniqueConstraint("operation_identity", name="uq_chat_round_operation_identity"),
    )
    op.create_index(op.f("ix_chat_rounds_conversation_id"), "chat_rounds", ["conversation_id"])
    op.create_index(op.f("ix_chat_rounds_task_id"), "chat_rounds", ["task_id"])
    # 同一会话只允许一个当前等待回合：补答消费后才会出现下一个。
    op.create_index(
        "uq_chat_round_waiting",
        "chat_rounds",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("state = 'waiting_user'"),
    )


def downgrade():
    op.drop_index("uq_chat_round_waiting", table_name="chat_rounds")
    op.drop_index(op.f("ix_chat_rounds_task_id"), table_name="chat_rounds")
    op.drop_index(op.f("ix_chat_rounds_conversation_id"), table_name="chat_rounds")
    op.drop_table("chat_rounds")
    op.drop_index(op.f("ix_job_invocations_state"), table_name="job_invocations")
    op.drop_index(op.f("ix_job_invocations_request_id"), table_name="job_invocations")
    op.drop_index(op.f("ix_job_invocations_task_id"), table_name="job_invocations")
    op.drop_table("job_invocations")
    op.drop_constraint("uq_chat_message_round_role", "chat_messages", type_="unique")
    op.create_unique_constraint(
        "uq_chat_message_task_role",
        "chat_messages",
        ["conversation_id", "task_id", "role"],
    )
    op.drop_column("chat_messages", "request_id")
    op.drop_constraint(op.f("ck_jobs_lease_generation_nonnegative"), "jobs", type_="check")
    op.drop_column("jobs", "lease_generation")
    op.drop_constraint(op.f("ck_households_input_version_nonnegative"), "households", type_="check")
    op.drop_column("households", "input_version")
