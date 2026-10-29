from sqlalchemy import JSON, Boolean, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.sessions.models import ID_TYPE


class HouseholdProfile(Base):
    __tablename__ = "household_profiles"
    household_id: Mapped[str] = mapped_column(
        ID_TYPE, ForeignKey("households.id"), primary_key=True
    )
    personalized: Mapped[bool] = mapped_column(Boolean, default=False)
    explicit_preferences: Mapped[list] = mapped_column(JSON, default=list)
    restrictions: Mapped[list] = mapped_column(JSON, default=list)
    targets: Mapped[list] = mapped_column(JSON, default=list)
    inferred: Mapped[list] = mapped_column(JSON, default=list)
    sources: Mapped[list] = mapped_column(JSON, default=list)
