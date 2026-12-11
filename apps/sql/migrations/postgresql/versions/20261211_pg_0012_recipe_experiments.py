"""探索配方实验区：候选版本、真实试做与按版本绑定的评分。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision = "20261211_pg_0012"
down_revision = "20261211_pg_0011"
branch_labels = None
depends_on = None


def upgrade():
    identity = sa.String(64, collation="C")
    timestamp = TIMESTAMP(timezone=True, precision=6)

    def household():
        return sa.Column(
            "household_id", identity, sa.ForeignKey("households.id"), nullable=False
        )

    op.create_table(
        "recipe_experiments",
        sa.Column("id", identity, primary_key=True),
        household(),
        sa.Column("result_ref", identity, nullable=False),
        # 契约里的 option_id 可省略；落库归一成空串，唯一约束才能覆盖「未指定选项」这一档。
        sa.Column("option_id", identity, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("recipe_id", identity, sa.ForeignKey("recipe_history.id")),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("created_at", timestamp, nullable=False),
        sa.Column("updated_at", timestamp, nullable=False),
        sa.CheckConstraint(
            "state IN ('saved','tried','rated','promoted','discarded')",
            name=op.f("ck_recipe_experiments_state_valid"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_recipe_experiments_version_positive")),
        # 同一用餐提案的同一选项只允许一个实验：result_ref+option_id 是稳定操作身份。
        sa.UniqueConstraint(
            "household_id", "result_ref", "option_id", name="uq_recipe_experiments_source_option"
        ),
    )
    op.create_index(
        "ix_recipe_experiments_household_id_updated_at",
        "recipe_experiments",
        ["household_id", "updated_at"],
        unique=False,
    )
    op.create_table(
        "recipe_experiment_trials",
        sa.Column("id", identity, primary_key=True),
        household(),
        sa.Column(
            "experiment_id",
            identity,
            sa.ForeignKey("recipe_experiments.id"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("made_at", timestamp, nullable=False),
        sa.Column("changes", sa.JSON),
        sa.Column("note", sa.Text),
        sa.Column("created_at", timestamp, nullable=False),
        sa.CheckConstraint(
            "version >= 1", name=op.f("ck_recipe_experiment_trials_version_positive")
        ),
        # 复合外键的引用目标：让评分能同时绑定 trial 与其版本号。
        sa.UniqueConstraint(
            "id", "version", name="uq_recipe_experiment_trials_id_version"
        ),
    )
    op.create_index(
        "ix_recipe_experiment_trials_experiment_id_version",
        "recipe_experiment_trials",
        ["experiment_id", "version"],
        unique=False,
    )
    op.create_table(
        "recipe_experiment_ratings",
        sa.Column("id", identity, primary_key=True),
        household(),
        sa.Column(
            "experiment_id",
            identity,
            sa.ForeignKey("recipe_experiments.id"),
            nullable=False,
        ),
        sa.Column("trial_id", identity, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("tasty", sa.Boolean),
        sa.Column("comment", sa.Text),
        sa.Column("created_at", timestamp, nullable=False),
        sa.CheckConstraint(
            "score >= 1 AND score <= 5", name=op.f("ck_recipe_experiment_ratings_score_range")
        ),
        sa.CheckConstraint(
            "version >= 1", name=op.f("ck_recipe_experiment_ratings_version_positive")
        ),
        # 评分必须挂在同一版本的真实试做记录上，改版后旧评分不可能被串到新版本。
        sa.ForeignKeyConstraint(
            ["trial_id", "version"],
            ["recipe_experiment_trials.id", "recipe_experiment_trials.version"],
            name="fk_recipe_experiment_ratings_trial_version",
        ),
    )
    op.create_index(
        "ix_recipe_experiment_ratings_experiment_id_version",
        "recipe_experiment_ratings",
        ["experiment_id", "version"],
        unique=False,
    )


def downgrade():
    op.drop_table("recipe_experiment_ratings")
    op.drop_table("recipe_experiment_trials")
    op.drop_table("recipe_experiments")
