"""模型配置的有效值计算：effective = 覆盖值 or 环境默认值。"""

from app.core.errors import AppError
from app.core.security import utcnow
from app.model_settings.constants import MODEL_FIELDS
from app.model_settings.repository import delete_row, read_row, upsert_row
from app.model_settings.schemas import (
    EffectiveModelsData,
    ModelSettingsData,
    ModelSettingsPatch,
    ModelTriple,
)


def configured_defaults(settings) -> dict[str, str]:
    """默认值只来自 AF_DEFAULT_* 配置；业务代码里不出现具体模型名。"""
    return {
        "vision_model": settings.default_vision_model,
        "chat_model": settings.default_chat_model,
        "embedding_model": settings.default_embedding_model,
    }


def _snapshot(row, defaults: dict[str, str]) -> ModelSettingsData:
    overrides = (
        {}
        if row is None
        else {field: getattr(row, field) for field in MODEL_FIELDS if getattr(row, field)}
    )
    effective = {field: overrides.get(field) or defaults[field] for field in MODEL_FIELDS}
    return ModelSettingsData(
        effective=ModelTriple(**effective),
        defaults=ModelTriple(**defaults),
        overridden=bool(overrides),
        updated_at=None if row is None else row.updated_at,
    )


def read_model_settings(sessions, settings) -> ModelSettingsData:
    with sessions() as db:
        return _snapshot(read_row(db), configured_defaults(settings))


def read_effective_models(sessions, settings) -> EffectiveModelsData:
    with sessions() as db:
        data = _snapshot(read_row(db), configured_defaults(settings))
    return EffectiveModelsData(effective=data.effective, updated_at=data.updated_at)


def write_model_settings(
    sessions, settings, patch: ModelSettingsPatch, updated_by: str
) -> ModelSettingsData:
    values = patch.provided()
    if not values:
        raise AppError(422, "VALIDATION_ERROR", "至少提交一个模型字段")
    with sessions.begin() as db:
        # 并发 PUT 都收敛到同一行：READ COMMITTED 避免 REPEATABLE READ 的序列化冲突。
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        row = upsert_row(db, values, updated_by, utcnow())
        return _snapshot(row, configured_defaults(settings))


def reset_model_settings(sessions, settings) -> ModelSettingsData:
    """删除覆盖行，回到环境默认值；行不存在时也视为成功。"""
    with sessions.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        delete_row(db)
        return _snapshot(None, configured_defaults(settings))
