"""Foundation: households, sessions, login limits, inventory reads and persistent jobs.

This is an immutable initial schema, not an implementation of event/ledger writes.
Downgrade destroys these tables and their data; use only for an empty isolated test DB.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261027_0001"
down_revision = None
branch_labels = None
depends_on = None


def identifier():
    return sa.String(64, collation="utf8mb4_bin")


def timestamp():
    return mysql.DATETIME(fsp=6)


def upgrade():
    op.create_table(
        "households",
        sa.Column("id", identifier(), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("inventory_version", sa.Integer(), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("created_at", timestamp(), nullable=False),
        sa.CheckConstraint(
            "inventory_version >= 0", name=op.f("ck_households_inventory_version_nonnegative")
        ),
        sa.CheckConstraint(
            "profile_version >= 0", name=op.f("ck_households_profile_version_nonnegative")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_households")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_table(
        "login_buckets",
        sa.Column("key_digest", identifier(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("expires_at", timestamp(), nullable=False),
        sa.CheckConstraint("attempts > 0", name=op.f("ck_login_buckets_attempts_positive")),
        sa.PrimaryKeyConstraint("key_digest", name=op.f("pk_login_buckets")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index(op.f("ix_login_buckets_expires_at"), "login_buckets", ["expires_at"])
    op.create_table(
        "users",
        sa.Column("id", identifier(), nullable=False),
        sa.Column("household_id", identifier(), nullable=False),
        sa.Column("account", sa.String(128, collation="utf8mb4_bin"), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", timestamp(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_users_household_id_households")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("account", name=op.f("uq_users_account")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index(op.f("ix_users_household_id"), "users", ["household_id"])
    op.create_table(
        "food_lots",
        sa.Column("id", identifier(), nullable=False),
        sa.Column("household_id", identifier(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 4), nullable=True),
        sa.Column("unit", sa.String(32), nullable=True),
        sa.Column("stored_at", timestamp(), nullable=True),
        sa.Column("cooked_at", timestamp(), nullable=True),
        sa.Column("opened_at", timestamp(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("information_gaps", sa.JSON(), nullable=False),
        sa.Column("risk_state", sa.String(32), nullable=False),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity >= 0", name=op.f("ck_food_lots_quantity_nonnegative")
        ),
        sa.CheckConstraint("version >= 0", name=op.f("ck_food_lots_version_nonnegative")),
        sa.CheckConstraint(
            "category IN ('fresh','leftover','snack','unknown')",
            name=op.f("ck_food_lots_category_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_food_lots_household_id_households")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_food_lots")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index("ix_food_lots_household_id_id", "food_lots", ["household_id", "id"])
    op.create_table(
        "jobs",
        sa.Column("id", identifier(), nullable=False),
        sa.Column("household_id", identifier(), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("dedupe_key", sa.String(191, collation="utf8mb4_bin"), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("payload_ref", sa.String(128), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.JSON(), nullable=True),
        sa.Column("lease_until", timestamp(), nullable=True),
        sa.Column("next_run_at", timestamp(), nullable=True),
        sa.Column("created_at", timestamp(), nullable=False),
        sa.Column("updated_at", timestamp(), nullable=False),
        sa.CheckConstraint("attempt >= 0", name=op.f("ck_jobs_attempt_nonnegative")),
        sa.CheckConstraint(
            "state IN ('queued','running','waiting_user','retryable','succeeded','failed')",
            name=op.f("ck_jobs_state_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_jobs_household_id_households")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.UniqueConstraint("dedupe_key", name=op.f("uq_jobs_dedupe_key")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index("ix_jobs_household_id_updated_at", "jobs", ["household_id", "updated_at"])
    op.create_index("ix_jobs_state_next_run_at", "jobs", ["state", "next_run_at"])
    op.create_table(
        "user_sessions",
        sa.Column("id", identifier(), nullable=False),
        sa.Column("user_id", identifier(), nullable=False),
        sa.Column("token_digest", identifier(), nullable=False),
        sa.Column("csrf_token", sa.String(64), nullable=False),
        sa.Column("created_at", timestamp(), nullable=False),
        sa.Column("expires_at", timestamp(), nullable=False),
        sa.Column("revoked_at", timestamp(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_sessions_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("token_digest", name=op.f("uq_user_sessions_token_digest")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"])
    op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"])


def downgrade():
    for table in ("user_sessions", "jobs", "food_lots", "users", "login_buckets", "households"):
        op.drop_table(table)
