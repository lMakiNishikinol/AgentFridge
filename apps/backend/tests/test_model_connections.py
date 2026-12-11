"""连接配置兼容原模型字段；密钥加密存储且不回传浏览器。"""

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app.application import create_app
from app.model_settings.models import ModelSettings
from tests.test_food_workspace import headers

TOKEN = "test-model-settings-service-token-2026"
pytestmark = pytest.mark.postgres


@pytest.fixture
def model_client(postgres_settings, identities, credentials, tmp_path):
    settings = postgres_settings.model_copy(
        update={
            "service_model_settings_token": SecretStr(TOKEN),
            "model_settings_key_file": tmp_path / "model.key",
        }
    )
    with TestClient(create_app(settings, configure_logs=False)) as client:
        response = client.post(
            "/api/v1/session",
            json={"account": "alice", "password": credentials[0]},
            headers={"Origin": "http://localhost:5173"},
        )
        yield client, response.json()["data"]


def test_connections_are_independent_encrypted_and_service_only(model_client, database):
    client, session = model_client
    path = "/api/v1/settings/models"
    secret = "fixture-api-key-never-a-real-secret"
    response = client.put(
        path,
        json={
            "chat_model": "custom-chat",
            "connections": {"chat": {"base_url": "https://provider.example/v1", "api_key": secret}},
        },
        headers=headers(session),
    )
    assert response.status_code == 200, response.text
    assert secret not in response.text
    data = response.json()["data"]
    assert data["connections"]["chat"] == {
        "base_url": "https://provider.example/v1",
        "key_configured": True,
    }
    assert data["connections"]["vision"]["key_configured"] is False
    with database() as db:
        stored = db.scalar(select(ModelSettings)).connections["chat"]["key"]
        assert stored and stored != secret
    assert client.get(path + "/runtime").status_code == 401
    runtime = client.get(path + "/runtime", headers={"Authorization": f"Bearer {TOKEN}"})
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["data"]["chat"]["api_key"] == secret
    # Empty key retains the existing encrypted key, so editing a name does not erase credentials.
    changed = client.put(
        path,
        json={"chat_model": "renamed", "connections": {"chat": {"api_key": ""}}},
        headers=headers(session),
    )
    assert changed.json()["data"]["connections"]["chat"]["key_configured"] is True
    cleared = client.put(
        path, json={"connections": {"chat": {"clear_key": True}}}, headers=headers(session)
    )
    assert cleared.json()["data"]["connections"]["chat"]["key_configured"] is False


def test_connection_probe_uses_saved_provider_and_reports_rejection(model_client, monkeypatch):
    client, session = model_client
    path = "/api/v1/settings/models"
    client.put(
        path,
        json={
            "connections": {
                "chat": {"base_url": "https://provider.example/v1", "api_key": "fixture"}
            }
        },
        headers=headers(session),
    )
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(401, json={"error": {"message": "private provider details"}})

    transport_client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: transport_client)
    response = client.post(path + "/chat/test", headers=headers(session))
    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "MODEL_CONNECTION_FAILED"
    assert str(seen[0].url) == "https://provider.example/v1/chat/completions"
    assert "private provider details" not in response.text
