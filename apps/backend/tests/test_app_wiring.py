"""应用装配测试：lifespan 是否按配置接上 AgentArts 云端运行时。

全部使用 httpx.MockTransport 替身与替身引擎：不触网、不连真实数据库、不读真实凭据。
"""

import types

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import application
from app.application import create_app
from app.core.config import Settings
from app.integration.agentarts_runtime import AgentArtsCloudRuntime
from app.integration.ports import DisabledCloudRuntime
from app.jobs.dependencies import cloud_runtime_for, get_cloud_runtime

ENDPOINT = "https://agentarts.example.test"
REGION = "cn-north-4"


def _settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "env": "test",
        "database_url": "postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
        "allowed_hosts": ["testserver"],
        "allowed_origins": ["http://localhost:5173"],
        "db_connect_timeout": 1,
    }
    values.update(overrides)
    return Settings(**values)


def _enabled_settings(**overrides) -> Settings:
    return _settings(
        agentarts_enabled=True,
        agentarts_endpoint=ENDPOINT,
        agentarts_region=REGION,
        agentarts_timeout=2,
        **overrides,
    )


def _install_async_client_spy(monkeypatch) -> list[httpx.AsyncClient]:
    """替换 lifespan 里的 AsyncClient 构造：记录实例并挂上禁止联网的 MockTransport。"""
    real = httpx.AsyncClient
    created: list[httpx.AsyncClient] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"应用装配与就绪探针不应联网：{request.url}")

    def factory(**kwargs):
        client = real(transport=httpx.MockTransport(handler), **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(application.httpx, "AsyncClient", factory)
    return created


def _stub_database(app) -> None:
    """替身引擎：只让 /readyz 的数据库分支通过，不建立真实连接。"""

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *args, **kwargs):
            return types.SimpleNamespace(scalar_one_or_none=lambda: app.state.schema_head)

    class Engine:
        def connect(self):
            return Connection()

    app.state.engine = Engine()


def test_disabled_agentarts_skips_async_client(monkeypatch):
    created = _install_async_client_spy(monkeypatch)
    app = create_app(_settings(), configure_logs=False)
    _stub_database(app)
    with TestClient(app) as client:
        response = client.get("/readyz")
        runtime = app.state.cloud_runtime

    assert response.status_code == 200
    assert response.json()["data"] == {
        "status": "ready",
        "database": "ok",
        "cloud_runtime": "disabled",
        "cloud_runtime_endpoint": "",
    }
    # 关闭时不建异步连接池，只装配既有占位实现。
    assert isinstance(runtime, DisabledCloudRuntime)
    assert created == []


def test_enabled_agentarts_wires_cloud_runtime(monkeypatch):
    created = _install_async_client_spy(monkeypatch)
    settings = _enabled_settings()
    app = create_app(settings, configure_logs=False)
    _stub_database(app)
    with TestClient(app) as client:
        response = client.get("/readyz")
        runtime = app.state.cloud_runtime
        # 请求侧依赖与 worker 侧入口必须拿到同一实例，不复制第二份。
        assert get_cloud_runtime(types.SimpleNamespace(app=app)) is runtime
        assert cloud_runtime_for(app) is runtime

    assert response.status_code == 200
    assert response.json()["data"] == {
        "status": "ready",
        "database": "ok",
        "cloud_runtime": "enabled",
        "cloud_runtime_endpoint": ENDPOINT,
    }
    assert isinstance(runtime, AgentArtsCloudRuntime)
    # 只建一个异步客户端，且超时取 AF_AGENTARTS_TIMEOUT。
    assert len(created) == 1
    assert created[0].timeout.read == settings.agentarts_timeout


def test_shutdown_closes_agentarts_async_client(monkeypatch):
    created = _install_async_client_spy(monkeypatch)
    app = create_app(_enabled_settings(), configure_logs=False)
    with TestClient(app):
        assert len(created) == 1
        assert created[0].is_closed is False
    assert created[0].is_closed is True


def test_startup_fails_with_clear_error_when_agentarts_config_missing():
    # 正常配置路径：启用但缺端点/区域时，Settings 构造期就拒绝启动。
    with pytest.raises(ValidationError, match="AF_AGENTARTS_ENDPOINT"):
        _settings(agentarts_enabled=True)

    # 绕过 Settings 校验的组装路径（model_copy 不重跑校验）也必须在启动期明确失败，
    # 而不是带病启动、等到请求路径才报错。
    broken = _settings().model_copy(
        update={"agentarts_enabled": True, "agentarts_endpoint": None, "agentarts_region": None}
    )
    with (
        pytest.raises(RuntimeError, match="AF_AGENTARTS_ENDPOINT"),
        TestClient(create_app(broken, configure_logs=False)),
    ):
        pass
