"""PostgreSQL model proposal. No registration, migration or startup DDL."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.sessions.models import ID_TYPE


class CatalogCategory(Base):
    __tablename__ = "catalog_categories"
    __table_args__ = (CheckConstraint("version >= 1", name="version_positive"),)
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[int] = mapped_column(Integer)


class CatalogFood(Base):
    __tablename__ = "catalog_foods"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("status IN ('active','inactive')", name="status_valid"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    canonical_name: Mapped[str] = mapped_column(String(255))
    normalized_name: Mapped[str] = mapped_column(String(255, collation="C"), index=True)
    locale: Mapped[str] = mapped_column(String(16, collation="C"))
    normalizer_version: Mapped[str] = mapped_column(String(32))
    category_id: Mapped[str] = mapped_column(ForeignKey("catalog_categories.id"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    source_ref: Mapped[str] = mapped_column(String(255))
    source_version: Mapped[str] = mapped_column(String(255))


class CatalogAlias(Base):
    __tablename__ = "catalog_aliases"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("status IN ('active','inactive')", name="status_valid"),
        UniqueConstraint("household_id", "normalized_alias", "locale", "food_id"),
        Index(
            "uq_catalog_aliases_global_target",
            "normalized_alias",
            "locale",
            "food_id",
            unique=True,
            postgresql_where=text("household_id IS NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    # NULL is global; non-NULL is visible only to the authenticated household.
    household_id: Mapped[str | None] = mapped_column(ForeignKey("households.id"), nullable=True)
    food_id: Mapped[str] = mapped_column(ForeignKey("catalog_foods.id"))
    alias_text: Mapped[str] = mapped_column(String(255))
    normalized_alias: Mapped[str] = mapped_column(String(255, collation="C"), index=True)
    locale: Mapped[str] = mapped_column(String(16, collation="C"))
    normalizer_version: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    source_ref: Mapped[str] = mapped_column(String(255))
    source_version: Mapped[str] = mapped_column(String(255))
