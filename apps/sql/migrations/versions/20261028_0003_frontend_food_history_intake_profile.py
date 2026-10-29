"""Food workspace: correction ledger, private local media, recipe/intake history, profile.

Adds only nullable/defaulted columns to existing data. No sample business data is inserted.
Downgrade discards the new workspace data; reserve it for empty isolated tests.

Revision ID: 20261028_0003
Revises: 20261027_0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261028_0003"
down_revision = "20261027_0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "household_profiles",
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("personalized", sa.Boolean(), nullable=False),
        sa.Column("explicit_preferences", sa.JSON(), nullable=False),
        sa.Column("restrictions", sa.JSON(), nullable=False),
        sa.Column("targets", sa.JSON(), nullable=False),
        sa.Column("inferred", sa.JSON(), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_household_profiles_household_id_households"),
        ),
        sa.PrimaryKeyConstraint("household_id", name=op.f("pk_household_profiles")),
    )
    op.create_table(
        "operations",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("response", sa.JSON(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_operations_household_id_households")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_operations")),
    )
    op.create_index(
        op.f("ix_operations_household_id"), "operations", ["household_id"], unique=False
    )
    op.create_table(
        "recipe_history",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("result_ref", sa.String(length=64, collation="utf8mb4_bin"), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("mode", sa.String(length=100), nullable=False),
        sa.Column("duration", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=False),
        sa.Column("ingredients", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("nutrition", sa.JSON(), nullable=True),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("deleted_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.CheckConstraint(
            "CAST(status AS BINARY) IN ('accepted','prepared','eaten')",
            name=op.f("ck_recipe_history_status_valid"),
        ),
        sa.CheckConstraint("version >= 0", name=op.f("ck_recipe_history_version_nonnegative")),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_recipe_history_household_id_households"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recipe_history")),
        sa.UniqueConstraint("result_ref", name=op.f("uq_recipe_history_result_ref")),
    )
    op.create_index(
        "ix_recipe_history_household_id_id", "recipe_history", ["household_id", "id"], unique=False
    )
    op.create_table(
        "audit_entries",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("actor_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("resource", sa.String(length=128), nullable=False),
        sa.Column("before", sa.JSON(), nullable=True),
        sa.Column("after", sa.JSON(), nullable=True),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["users.id"], name=op.f("fk_audit_entries_actor_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_audit_entries_household_id_households"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_entries")),
    )
    op.create_index(
        op.f("ix_audit_entries_household_id"), "audit_entries", ["household_id"], unique=False
    )
    op.create_table(
        "intakes",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("recorded_by", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("recipe_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("consumed_on", sa.Date(), nullable=False),
        sa.Column("portion", sa.String(length=80), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("nutrition", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("deleted_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.CheckConstraint(
            "CAST(origin AS BINARY) IN ('recipe','outside')", name=op.f("ck_intakes_origin_valid")
        ),
        sa.CheckConstraint("version >= 0", name=op.f("ck_intakes_version_nonnegative")),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_intakes_household_id_households")
        ),
        sa.ForeignKeyConstraint(
            ["recipe_id"], ["recipe_history.id"], name=op.f("fk_intakes_recipe_id_recipe_history")
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["users.id"], name=op.f("fk_intakes_recorded_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_intakes")),
    )
    op.create_index(
        "ix_intakes_household_id_consumed_on",
        "intakes",
        ["household_id", "consumed_on"],
        unique=False,
    )
    op.create_table(
        "inventory_adjustments",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("lot_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("actor_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("quantity_before", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("quantity_after", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("unit_before", sa.String(length=32), nullable=True),
        sa.Column("unit_after", sa.String(length=32), nullable=True),
        sa.Column("delta", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["users.id"], name=op.f("fk_inventory_adjustments_actor_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_inventory_adjustments_household_id_households"),
        ),
        sa.ForeignKeyConstraint(
            ["lot_id"], ["food_lots.id"], name=op.f("fk_inventory_adjustments_lot_id_food_lots")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_adjustments")),
    )
    op.create_index(
        op.f("ix_inventory_adjustments_household_id"),
        "inventory_adjustments",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_inventory_adjustments_lot_id"), "inventory_adjustments", ["lot_id"], unique=False
    )
    op.create_table(
        "lot_photos",
        sa.Column("id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("household_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("lot_id", sa.String(length=64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("media_type", sa.String(length=32), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_lot_photos_household_id_households")
        ),
        sa.ForeignKeyConstraint(
            ["lot_id"], ["food_lots.id"], name=op.f("fk_lot_photos_lot_id_food_lots")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lot_photos")),
    )
    op.create_index(
        op.f("ix_lot_photos_household_id"), "lot_photos", ["household_id"], unique=False
    )
    op.create_index(op.f("ix_lot_photos_lot_id"), "lot_photos", ["lot_id"], unique=False)
    op.add_column("food_lots", sa.Column("purchased_on", sa.Date(), nullable=True))
    op.add_column("food_lots", sa.Column("cooked_on", sa.Date(), nullable=True))
    op.add_column("food_lots", sa.Column("opened_on", sa.Date(), nullable=True))
    op.add_column("food_lots", sa.Column("expires_at", mysql.DATETIME(fsp=6), nullable=True))
    op.add_column("food_lots", sa.Column("expiry_source", sa.String(length=255), nullable=True))
    op.add_column(
        "food_lots", sa.Column("long_stored", sa.Boolean(), server_default="0", nullable=False)
    )
    op.add_column(
        "food_lots",
        sa.Column("storage_note", sa.String(length=1000), server_default="", nullable=False),
    )
    op.add_column("food_lots", sa.Column("nutrition", sa.JSON(), nullable=True))
    op.add_column(
        "households", sa.Column("recipes_version", sa.Integer(), server_default="0", nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_households_recipes_version_nonnegative"), "households", "recipes_version >= 0"
    )


def downgrade():
    op.drop_constraint(
        op.f("ck_households_recipes_version_nonnegative"), "households", type_="check"
    )
    op.drop_column("households", "recipes_version")
    op.drop_column("food_lots", "nutrition")
    op.drop_column("food_lots", "storage_note")
    op.drop_column("food_lots", "long_stored")
    op.drop_column("food_lots", "expiry_source")
    op.drop_column("food_lots", "expires_at")
    op.drop_column("food_lots", "opened_on")
    op.drop_column("food_lots", "cooked_on")
    op.drop_column("food_lots", "purchased_on")
    op.drop_table("lot_photos")
    op.drop_table("inventory_adjustments")
    op.drop_table("intakes")
    op.drop_table("audit_entries")
    op.drop_table("recipe_history")
    op.drop_table("operations")
    op.drop_table("household_profiles")
