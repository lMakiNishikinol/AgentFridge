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


def _snapshot(row, defaults: dict[str, str], settings=None) -> ModelSettingsData:
    overrides = (
        {}
        if row is None
        else {field: getattr(row, field) for field in MODEL_FIELDS if getattr(row, field)}
    )
    effective = {field: overrides.get(field) or defaults[field] for field in MODEL_FIELDS}
    return ModelSettingsData(
        effective=ModelTriple(**effective),
        connections=connection_views(row, settings) if settings else {},
        defaults=ModelTriple(**defaults),
        overridden=bool(overrides or (row and row.connections)),
        updated_at=None if row is None else row.updated_at,
    )


def read_model_settings(sessions, settings) -> ModelSettingsData:
    with sessions() as db:
        return _snapshot(read_row(db), configured_defaults(settings), settings)


def read_effective_models(sessions, settings) -> EffectiveModelsData:
    with sessions() as db:
        data = _snapshot(read_row(db), configured_defaults(settings), settings)
    return EffectiveModelsData(effective=data.effective, updated_at=data.updated_at)


def write_model_settings(
    sessions, settings, patch: ModelSettingsPatch, updated_by: str
) -> ModelSettingsData:
    values = patch.provided()
    if not values and not patch.connections:
        raise AppError(422, "VALIDATION_ERROR", "至少提交一个模型字段")
    with sessions.begin() as db:
        # 并发 PUT 都收敛到同一行：READ COMMITTED 避免 REPEATABLE READ 的序列化冲突。
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        if patch.connections:
            row = upsert_row(db, {}, updated_by, utcnow())
            connections = dict(row.connections or {}) if row else {}
            for purpose, change in patch.connections.items():
                value = dict(connections.get(purpose, {}))
                if change.base_url is not None:
                    value["base_url"] = change.base_url
                if change.clear_key:
                    value["key"] = ""
                elif change.api_key is not None and change.api_key.get_secret_value():
                    value["key"] = (
                        cipher(settings)
                        .encrypt(change.api_key.get_secret_value().encode())
                        .decode()
                    )
                connections[purpose] = value
            values["connections"] = connections
        row = upsert_row(db, values, updated_by, utcnow())
        return _snapshot(row, configured_defaults(settings), settings)


def reset_model_settings(sessions, settings) -> ModelSettingsData:
    """删除覆盖行，回到环境默认值；行不存在时也视为成功。"""
    with sessions.begin() as db:
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
        delete_row(db)
        return _snapshot(None, configured_defaults(settings), settings)


PURPOSES = ("vision", "chat", "embedding")


def cipher(settings):
    import os

    from cryptography.fernet import Fernet

    path = settings.model_settings_key_file or settings.local_media_dir / ".model-settings.key"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as target:
            target.write(Fernet.generate_key())
    return Fernet(path.read_bytes())


def connection_views(row, settings):
    values = row.connections or {} if row else {}
    return {
        purpose: {
            "base_url": values.get(purpose, {}).get(
                "base_url", getattr(settings, f"default_{purpose}_api_base")
            ),
            "key_configured": bool(
                values.get(purpose, {}).get("key")
                or getattr(settings, f"default_{purpose}_api_key").get_secret_value()
            ),
        }
        for purpose in PURPOSES
    }


def runtime_connections(sessions, settings):
    with sessions() as db:
        row = read_row(db)
        view = _snapshot(row, configured_defaults(settings), settings)
        saved = row.connections or {} if row else {}
        result = {}
        for purpose in PURPOSES:
            stored = saved.get(purpose, {})
            encrypted = stored.get("key")
            key = (
                cipher(settings).decrypt(encrypted.encode()).decode()
                if encrypted
                else getattr(settings, f"default_{purpose}_api_key").get_secret_value()
            )
            result[purpose] = {
                "model": getattr(view.effective, f"{purpose}_model"),
                "base_url": view.connections[purpose].base_url,
                "api_key": key,
            }
        return result


def test_connection(sessions, settings, purpose):
    import httpx

    value = runtime_connections(sessions, settings)[purpose]
    if not value["base_url"]:
        raise AppError(422, "MODEL_NOT_CONFIGURED", "请填写 API 地址并保存")
    suffix = "/embeddings" if purpose == "embedding" else "/chat/completions"
    body = (
        {"model": value["model"], "input": "连接测试"}
        if purpose == "embedding"
        else {
            "model": value["model"],
            "messages": [{"role": "user", "content": "Reply OK"}],
            "max_tokens": 16,
        }
    )
    try:
        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            response = client.post(
                value["base_url"].rstrip("/") + suffix,
                json=body,
                headers={"Authorization": f"Bearer {value['api_key']}"},
            )
        if response.status_code != 200:
            raise AppError(
                502, "MODEL_CONNECTION_FAILED", f"模型服务返回 HTTP {response.status_code}"
            )
        data = response.json()
        if not isinstance(data, dict) or not data.get(
            "data" if purpose == "embedding" else "choices"
        ):
            raise AppError(502, "MODEL_CONNECTION_FAILED", "模型服务响应格式不匹配")
    except (httpx.HTTPError, ValueError) as exc:
        raise AppError(
            502, "MODEL_CONNECTION_FAILED", "无法连接模型服务，请检查地址与 Key"
        ) from exc
    return {"connected": True, "purpose": purpose}
