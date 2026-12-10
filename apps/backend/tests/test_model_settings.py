"""模型配置：环境默认、覆盖写入、校验、reset、并发单行与服务令牌读取。"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from app.application import create_app
from app.core.config import Settings
from app.model_settings.constants import MODEL_NAME_MAX_LENGTH
from app.model_settings.models import ModelSettings

ORIGIN = "http://localhost:5173"
MODELS = "/api/v1/settings/models"
# 等价于 .env 里的 AF_DEFAULT_VISION_MODEL / AF_DEFAULT_CHAT_MODEL / AF_DEFAULT_EMBEDDING_MODEL。
ENV_DEFAULTS = {
    "vision_model": "env-vision-model",
    "chat_model": "env-chat-model",
    "embedding_model": "env-embedding-model",
}
SERVICE_TOKEN = "service-token-for-model-settings-tests-2026"


def bare_settings(**overrides) -> Settings:
    """不读 .env 的配置；环境变量仍参与，用于验证 AF_DEFAULT_* 的来源。"""
    return Settings(
        _env_file=None,
        env="test",
        database_url="postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
        allowed_hosts=["testserver"],
        allowed_origins=[ORIGIN],
        **overrides,
    )


def test_documented_fallbacks_when_environment_is_silent(monkeypatch):
    for name in ("AF_DEFAULT_VISION_MODEL", "AF_DEFAULT_CHAT_MODEL", "AF_DEFAULT_EMBEDDING_MODEL"):
        monkeypatch.delenv(name, raising=False)
    settings = bare_settings()
    assert settings.default_vision_model == "qwen3.8-flash"
    assert settings.default_chat_model == "deepseek-flash"
    assert settings.default_embedding_model == "text-embedding-v4"


def test_environment_variables_supply_the_defaults(monkeypatch):
    for field, value in ENV_DEFAULTS.items():
        monkeypatch.setenv(f"AF_DEFAULT_{field.upper()}", value)
    settings = bare_settings()
    assert settings.default_vision_model == ENV_DEFAULTS["vision_model"]
    assert settings.default_chat_model == ENV_DEFAULTS["chat_model"]
    assert settings.default_embedding_model == ENV_DEFAULTS["embedding_model"]


@pytest.fixture
def configured_settings(postgres_settings):
    """把环境默认值和服务令牌写进配置，等价于 .env 里设置了这几项。"""
    return postgres_settings.model_copy(
        update={
            "default_vision_model": ENV_DEFAULTS["vision_model"],
            "default_chat_model": ENV_DEFAULTS["chat_model"],
            "default_embedding_model": ENV_DEFAULTS["embedding_model"],
            "service_model_settings_token": SecretStr(SERVICE_TOKEN),
        }
    )


@pytest.fixture
def client(configured_settings, identities):
    with TestClient(create_app(configured_settings, configure_logs=False)) as test_client:
        yield test_client


@pytest.fixture
def headers(client, credentials):
    response = client.post(
        "/api/v1/session",
        headers={"Origin": ORIGIN},
        json={"account": "alice", "password": credentials[0]},
    )
    assert response.status_code == 201, response.text
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


@pytest.mark.postgres
def test_get_reports_environment_defaults_and_no_row(client, headers, database):
    """①表为空时只读默认值，不预写行。"""
    data = client.get(MODELS, headers=headers).json()["data"]
    assert data["effective"] == ENV_DEFAULTS
    assert data["defaults"] == ENV_DEFAULTS
    assert data["overridden"] is False
    assert data["updated_at"] is None
    with database() as db:
        assert db.scalar(select(func.count()).select_from(ModelSettings)) == 0


@pytest.mark.postgres
def test_put_changes_effective_and_persists_single_row(client, headers, database, identities):
    """②PUT 只覆盖提交的字段，其余继续回落到默认值。"""
    response = client.put(MODELS, headers=headers, json={"chat_model": "override-chat"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["effective"]["chat_model"] == "override-chat"
    assert data["effective"]["vision_model"] == ENV_DEFAULTS["vision_model"]
    assert data["effective"]["embedding_model"] == ENV_DEFAULTS["embedding_model"]
    assert data["defaults"] == ENV_DEFAULTS
    assert data["overridden"] is True
    assert data["updated_at"] is not None
    assert client.get(MODELS, headers=headers).json()["data"] == data
    with database() as db:
        rows = db.scalars(select(ModelSettings)).all()
        assert len(rows) == 1
        assert rows[0].vision_model is None
        assert rows[0].updated_by == identities["alice"]


@pytest.mark.postgres
@pytest.mark.parametrize(
    "value",
    ["", " ", "-leading-dash", "has space", "model/中文", "a" * (MODEL_NAME_MAX_LENGTH + 1)],
)
def test_invalid_model_names_are_rejected(client, headers, database, value):
    """③空值、超长与非法字符全部拒绝，且不落任何行。"""
    for field in ("vision_model", "chat_model", "embedding_model"):
        response = client.put(MODELS, headers=headers, json={field: value})
        assert response.status_code == 422, (field, value, response.text)
    assert client.get(MODELS, headers=headers).json()["data"]["overridden"] is False
    with database() as db:
        assert db.scalar(select(func.count()).select_from(ModelSettings)) == 0


@pytest.mark.postgres
def test_empty_patch_is_rejected(client, headers):
    response = client.put(MODELS, headers=headers, json={})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.postgres
def test_reset_returns_to_environment_defaults(client, headers, database):
    """④reset 清除覆盖并回到默认值，重复调用保持幂等。"""
    override = {
        "vision_model": "override-vision",
        "chat_model": "override-chat",
        "embedding_model": "override-embedding",
    }
    assert client.put(MODELS, headers=headers, json=override).status_code == 200
    response = client.post(f"{MODELS}/reset", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["effective"] == ENV_DEFAULTS
    assert data["overridden"] is False
    assert data["updated_at"] is None
    with database() as db:
        assert db.scalar(select(func.count()).select_from(ModelSettings)) == 0
    assert client.post(f"{MODELS}/reset", headers=headers).json()["data"] == data


@pytest.mark.postgres
def test_concurrent_puts_keep_a_single_row(client, headers, database):
    """⑤并发 PUT 全部成功，且表内始终只有一行。"""
    names = [f"concurrent-chat-{index}" for index in range(8)]

    def write(name):
        return client.put(MODELS, headers=headers, json={"chat_model": name})

    with ThreadPoolExecutor(max_workers=len(names)) as threads:
        responses = list(threads.map(write, names))
    assert [response.status_code for response in responses] == [200] * len(names)
    with database() as db:
        assert db.scalar(select(func.count()).select_from(ModelSettings)) == 1
        assert db.scalar(select(ModelSettings.chat_model)) in set(names)


@pytest.mark.postgres
def test_effective_endpoint_authenticates_service_token(client, headers):
    """运行时接口：服务令牌可读、错误令牌 401、无凭据 401。"""
    saved = client.put(MODELS, headers=headers, json={"vision_model": "runtime-vision"})
    assert saved.status_code == 200, saved.text
    client.cookies.clear()
    assert client.get(f"{MODELS}/effective").status_code == 401
    bearer = {"Authorization": f"Bearer {SERVICE_TOKEN}"}
    response = client.get(f"{MODELS}/effective", headers=bearer)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["effective"]["vision_model"] == "runtime-vision"
    assert data["effective"]["chat_model"] == ENV_DEFAULTS["chat_model"]
    assert data["updated_at"] is not None
    assert "defaults" not in data
    wrong = client.get(f"{MODELS}/effective", headers={"Authorization": f"Bearer {'x' * 40}"})
    assert wrong.status_code == 401
