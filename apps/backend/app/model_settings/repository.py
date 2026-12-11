"""model_settings 单行的读取与原子写入；读取路径绝不预写行。"""

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.model_settings.constants import SINGLETON_ID
from app.model_settings.models import ModelSettings


def read_row(db) -> ModelSettings | None:
    """返回单行配置；表为空时返回 None，由上层回落到环境默认值。"""
    return db.scalar(select(ModelSettings).where(ModelSettings.id == SINGLETON_ID))


def upsert_row(db, values: dict[str, object], updated_by: str, now: datetime) -> ModelSettings:
    """一条 INSERT ... ON CONFLICT 完成插入或更新，并发写只会落在同一行。"""
    statement = (
        pg_insert(ModelSettings)
        .values(id=SINGLETON_ID, updated_by=updated_by, updated_at=now, **values)
        .on_conflict_do_update(
            index_elements=[ModelSettings.id],
            set_={"updated_at": now, "updated_by": updated_by, **values},
        )
        .returning(ModelSettings)
        .execution_options(populate_existing=True)
    )
    return db.scalars(statement).one()


def delete_row(db) -> None:
    """清除全部覆盖；行不存在时同样是成功，reset 因此是幂等的。"""
    db.execute(delete(ModelSettings).where(ModelSettings.id == SINGLETON_ID))
