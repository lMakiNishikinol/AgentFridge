"""探索配方的实验区：候选版本、真实试做、评分绑定与转菜谱历史。"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE

EXPERIMENT_STATES = ("saved", "tried", "rated", "promoted", "discarded")


class RecipeExperiment(Base):
    """一个实验配方只保存当前版本；旧版本由 trials 的 version 留痕。"""

    __tablename__ = "recipe_experiments"
    __table_args__ = (
        CheckConstraint(
            "state IN ('saved','tried','rated','promoted','discarded')", name="state_valid"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        UniqueConstraint(
            "household_id", "result_ref", "option_id", name="uq_recipe_experiments_source_option"
        ),
        Index("ix_recipe_experiments_household_id_updated_at", "household_id", "updated_at"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    result_ref: Mapped[str] = mapped_column(ID_TYPE)
    option_id: Mapped[str] = mapped_column(ID_TYPE, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    state: Mapped[str] = mapped_column(String(16), default="saved")
    recipe_id: Mapped[str | None] = mapped_column(ForeignKey("recipe_history.id"), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class RecipeExperimentTrial(Base):
    """一次真实试做；changes 非空表示这轮同时改版，version 指向改动后的版本。"""

    __tablename__ = "recipe_experiment_trials"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        UniqueConstraint("id", "version", name="uq_recipe_experiment_trials_id_version"),
        Index("ix_recipe_experiment_trials_experiment_id_version", "experiment_id", "version"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    experiment_id: Mapped[str] = mapped_column(ForeignKey("recipe_experiments.id"))
    version: Mapped[int] = mapped_column(Integer)
    made_at: Mapped[datetime] = mapped_column(UTCDateTime())
    changes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class RecipeExperimentRating(Base):
    """评分只对同一版本的试做有效；(trial_id, version) 复合外键把它钉住。"""

    __tablename__ = "recipe_experiment_ratings"
    __table_args__ = (
        CheckConstraint("score >= 1 AND score <= 5", name="score_range"),
        CheckConstraint("version >= 1", name="version_positive"),
        ForeignKeyConstraint(
            ["trial_id", "version"],
            [
                "recipe_experiment_trials.id",
                "recipe_experiment_trials.version",
            ],
            name="fk_recipe_experiment_ratings_trial_version",
        ),
        Index("ix_recipe_experiment_ratings_experiment_id_version", "experiment_id", "version"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    experiment_id: Mapped[str] = mapped_column(ForeignKey("recipe_experiments.id"))
    trial_id: Mapped[str] = mapped_column(ID_TYPE)
    version: Mapped[int] = mapped_column(Integer)
    score: Mapped[int] = mapped_column(Integer)
    tasty: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
