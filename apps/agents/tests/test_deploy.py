"""部署装配的离线验证：配置、授权、媒体、模型出网与工厂。"""

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import HumanMessage
from langchain_core.prompt_values import ChatPromptValue

from fridge_agents.deploy.auth import (
    Authorization,
    MediaGrant,
    StaticAuthorizationRegistry,
    build_authorizer,
    extract_identity,
)
from fridge_agents.deploy.factory import build
from fridge_agents.deploy.media import MediaFetcher, MediaPolicy, checked_host
from fridge_agents.deploy.models import (
    BailianHttpConnection,
    HttpVisionProvider,
    service_origin,
)
from fridge_agents.deploy.settings import Settings, SettingsError
from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.transport.agentarts import Invocation
from fridge_agents.vision.schemas import VisionInput

AGENTS_ROOT = Path(__file__).resolve().parents[1]
MODEL_URL = "https://dashscope.aliyuncs.com"
IMAGE = b"\xff\xd8\xff\xe0fixture-jpeg"
DIGEST = hashlib.sha256(IMAGE).hexdigest()
MEDIA_URL = f"https://obs.cn-north-4.myhuaweicloud.com/signed/{DIGEST}.jpg"


def test_runtime_factory_requires_an_authorization_registry(monkeypatch):
    """两条登记表入口都要显式配置；都不给时工厂必须失败关闭。"""
    env = base_env()
    env.pop("AGENTFRIDGE_DEV_REGISTRY", None)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(SettingsError, match="AGENTFRIDGE_DEV_REGISTRY"):
        build()


def base_env(**overrides) -> dict[str, str]:
    env = {
        "AGENTFRIDGE_WORKSPACE": str(AGENTS_ROOT),
        "AGENTFRIDGE_CHECKPOINT_DIR": str(AGENTS_ROOT / ".local/deploy-test/checkpoints"),
        "AGENTFRIDGE_TOOL_STATE_DIR": str(AGENTS_ROOT / ".local/deploy-test/tools"),
        "AGENTFRIDGE_MODEL_BASE_URL": MODEL_URL,
        "AGENTFRIDGE_MODEL_API_KEY": "sk-unit-test",
        "AGENTFRIDGE_IDENTITY_FIELD": "x-agentarts-app-key",
        # 工厂用例只验证其他入口；普通查询默认装配需要模型与 MCP，这里显式关掉。
        "AGENTFRIDGE_QUERY_ENABLED": "0",
        # 主管判断是主图必备入口：模型密钥必须在启动阶段可用，不允许回落关键词路由。
        "DEEPSEEK_API_KEY": "sk-deepseek-test",
        "AGENTFRIDGE_DEV_REGISTRY": json.dumps(
            {
                "app-1": {
                    "household_id": "hh-1",
                    "context_id": "ctx-1",
                    "entries": ["R01", "R02", "resume"],
                    "media": {"m-1": {"url": MEDIA_URL, "sha256": DIGEST}},
                }
            }
        ),
    }
    env.update(overrides)
    return {key: value for key, value in env.items() if value is not None}


def auth_record(**overrides) -> Authorization:
    data = {
        "identity": "app-1",
        "household_id": "hh-1",
        "context_id": "ctx-1",
        "entries": frozenset({"R01", "R02", "resume"}),
        "media": {"m-1": MediaGrant(url=MEDIA_URL, sha256=DIGEST)},
    }
    data.update(overrides)
    return Authorization(**data)


def media_client(status: int = 200, body: bytes = IMAGE) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def fetcher(**overrides) -> MediaFetcher:
    options = {"directory": AGENTS_ROOT / ".local/deploy-test/media"}
    options.update(overrides)
    policy = MediaPolicy(allowed_hosts=("myhuaweicloud.com",), **options)
    return MediaFetcher(policy, client=media_client())


def device_payload(digest: str = DIGEST) -> dict:
    return {
        "request": {
            "request_id": "req-1",
            "task_id": "task-1",
            "event_id": "event-1",
            "observed_event_version": 1,
            "inference_run_id": "run-1",
            "images": [{"frame_id": "frame-1", "media_ref": "m-1", "sha256": digest}],
        }
    }


# --- 配置 -------------------------------------------------------------------


def test_settings_reports_every_missing_name():
    with pytest.raises(SettingsError) as excinfo:
        Settings.from_env({"AGENTFRIDGE_WORKSPACE": str(AGENTS_ROOT)})
    message = str(excinfo.value)
    assert "AGENTFRIDGE_MODEL_API_KEY" in message
    assert "AGENTFRIDGE_IDENTITY_FIELD" in message


def test_settings_rejects_media_directory_outside_workspace():
    with pytest.raises(SettingsError, match="MEDIA_DIR"):
        Settings.from_env(base_env(AGENTFRIDGE_MEDIA_DIR="C:/elsewhere/media"))


def test_settings_requires_a_registry():
    env = base_env(AGENTFRIDGE_DEV_REGISTRY=None)
    with pytest.raises(SettingsError, match="REGISTRY"):
        Settings.from_env(env)


def test_settings_rejects_short_rag_token():
    with pytest.raises(SettingsError, match="RAG_API_TOKEN"):
        Settings.from_env(
            base_env(AGENTFRIDGE_RAG_URL="https://rag.example.com", RAG_API_TOKEN="short")
        )


def test_settings_hides_credentials_in_repr():
    settings = Settings.from_env(base_env())
    assert "sk-unit-test" not in repr(settings)
    assert settings.media.directory.is_relative_to(AGENTS_ROOT)


# --- 身份与授权 -------------------------------------------------------------


def test_extract_identity_prefers_headers():
    context = {"headers": {"x-agentarts-app-key": "app-1"}}
    assert extract_identity(context, "x-agentarts-app-key") == "app-1"


def test_extract_identity_fails_closed():
    with pytest.raises(AgentFailure) as excinfo:
        extract_identity(object(), "x-agentarts-app-key")
    assert excinfo.value.detail.code == "PLATFORM_IDENTITY_MISSING"


def test_authorizer_rejects_unregistered_caller():
    registry = StaticAuthorizationRegistry({"app-1": {"household_id": "hh-1", "context_id": "ctx-1",
                                                     "entries": ["R02"]}})
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="R02", input={}), {"headers": {"x-agentarts-app-key": "other"}})
    assert excinfo.value.detail.code == "UNAUTHORIZED_CALLER"


def test_authorizer_rejects_entry_not_granted():
    registry = StaticAuthorizationRegistry({"app-1": {"household_id": "hh-1", "context_id": "ctx-1",
                                                     "entries": ["R02"]}})
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="R01", input={}), {"headers": {"x-agentarts-app-key": "app-1"}})
    assert excinfo.value.detail.code == "ENTRY_NOT_ALLOWED"


def test_authorizer_rejects_scope_mismatch():
    registry = StaticAuthorizationRegistry({"app-1": {"household_id": "hh-1", "context_id": "ctx-1",
                                                     "entries": ["R02"]}})
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    payload = {"scope": {"household_id": "hh-2", "task_id": "task-1", "input_version": 1},
               "request": {"context_id": "ctx-1", "task_id": "task-1"}}
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="R02", input=payload), {"headers": {"x-agentarts-app-key": "app-1"}})
    assert excinfo.value.detail.code == "SCOPE_MISMATCH"


def test_authorizer_rejects_unauthorized_media():
    registry = StaticAuthorizationRegistry({"app-1": auth_record(media={})})
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="R01", input=device_payload()),
                  {"headers": {"x-agentarts-app-key": "app-1"}})
    assert excinfo.value.detail.code == "MEDIA_NOT_AUTHORIZED"


def test_authorizer_rejects_digest_mismatch():
    registry = StaticAuthorizationRegistry({"app-1": auth_record()})
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="R01", input=device_payload("0" * 64)),
                  {"headers": {"x-agentarts-app-key": "app-1"}})
    assert excinfo.value.detail.code == "MEDIA_DIGEST_MISMATCH"


def test_authorizer_device_injects_local_image():
    registry = StaticAuthorizationRegistry({"app-1": auth_record()})
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    result = authorize(Invocation(entry="R01", input=device_payload()),
                       {"headers": {"x-agentarts-app-key": "app-1"}})
    value = VisionInput.model_validate(result.input)
    image = Path(value.local_images["m-1"])
    assert image.is_file()
    assert hashlib.sha256(image.read_bytes()).hexdigest() == DIGEST


def test_authorizer_resume_checks_both_rounds():
    registry = StaticAuthorizationRegistry({"app-1": auth_record()})
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    good = {"scope": {"household_id": "hh-1", "task_id": "task-1", "input_version": 1},
            "request": {"context_id": "ctx-1", "task_id": "task-1"}}
    bad = {"scope": {"household_id": "hh-1", "task_id": "task-1", "input_version": 2},
           "request": {"context_id": "ctx-2", "task_id": "task-1"}}
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="resume", input={"original": good, "reply": bad}),
                  {"headers": {"x-agentarts-app-key": "app-1"}})
    assert excinfo.value.detail.code == "CONTEXT_MISMATCH"


# --- 媒体 -------------------------------------------------------------------


def test_authorizer_accepts_platform_context_when_registry_omits_it():
    # 真实业务每轮新建 context；登记只有家庭时，上下文由平台验证后的调用自带。
    registry = StaticAuthorizationRegistry(
        {"app-1": {"household_id": "hh-1", "entries": ["R02"]}}
    )
    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key")
    payload = {"scope": {"household_id": "hh-1", "task_id": "task-9", "input_version": 3},
               "request": {"context_id": "ctx-9", "task_id": "task-9"}}
    assert authorize(Invocation(entry="R02", input=payload),
                     {"headers": {"x-agentarts-app-key": "app-1"}}).input == payload


def test_authorizer_device_uses_dynamic_grant():
    registry = StaticAuthorizationRegistry({"app-1": auth_record(media={})})

    def grants(ref):
        return MediaGrant(url=MEDIA_URL, sha256=DIGEST) if ref == "m-1" else None

    authorize = build_authorizer(registry, fetcher(), "x-agentarts-app-key", grants=grants)
    result = authorize(Invocation(entry="R01", input=device_payload()),
                       {"headers": {"x-agentarts-app-key": "app-1"}})
    assert hashlib.sha256(Path(result.input["local_images"]["m-1"]).read_bytes()).hexdigest() == DIGEST


def test_authorizer_device_rejects_unknown_media_from_grant_source():
    registry = StaticAuthorizationRegistry({"app-1": auth_record(media={})})
    authorize = build_authorizer(
        registry, fetcher(), "x-agentarts-app-key", grants=lambda ref: None
    )
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="R01", input=device_payload()),
                  {"headers": {"x-agentarts-app-key": "app-1"}})
    assert excinfo.value.detail.code == "MEDIA_NOT_AUTHORIZED"


def test_media_host_allowlist():
    with pytest.raises(AgentFailure) as excinfo:
        checked_host("https://example.com/a.jpg", ("myhuaweicloud.com",))
    assert excinfo.value.detail.code == "MEDIA_HOST_DENIED"
    with pytest.raises(AgentFailure):
        checked_host("http://obs.myhuaweicloud.com/a.jpg", ("myhuaweicloud.com",))


def test_media_fetcher_verifies_digest():
    path = fetcher().fetch("m-1", MEDIA_URL, DIGEST)
    assert path.read_bytes() == IMAGE
    assert fetcher().fetch("m-1", MEDIA_URL, DIGEST) == path  # 幂等重取


def test_media_fetcher_rejects_wrong_digest():
    with pytest.raises(AgentFailure) as excinfo:
        fetcher().fetch("m-1", MEDIA_URL, "1" * 64)
    assert excinfo.value.detail.code == "MEDIA_DIGEST_MISMATCH"


def test_media_fetcher_enforces_size_limit():
    body = b"0123456789"
    digest = hashlib.sha256(body).hexdigest()
    policy = MediaPolicy(
        directory=AGENTS_ROOT / ".local/deploy-test/media",
        allowed_hosts=("myhuaweicloud.com",),
        max_bytes=4,
    )
    with pytest.raises(AgentFailure) as excinfo:
        MediaFetcher(policy, client=media_client(body=body)).fetch("m-1", MEDIA_URL, digest)
    assert excinfo.value.detail.code == "MEDIA_TOO_LARGE"


# --- 模型出网 ---------------------------------------------------------------


def test_service_origin_rejects_other_hosts():
    with pytest.raises(AgentFailure) as excinfo:
        service_origin("https://evil.example.com")
    assert excinfo.value.detail.code == "ENDPOINT_UNSUPPORTED"
    assert service_origin("https://dashscope.aliyuncs.com/compatible-mode/v1") == MODEL_URL


def test_vision_provider_maps_auth_failure():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(401)))
    provider = HttpVisionProvider(MODEL_URL, "sk", client=client)
    image = AGENTS_ROOT / ".local/deploy-test/media/image.jpg"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(IMAGE)
    with pytest.raises(AgentFailure) as excinfo:
        provider.describe(image, ChatPromptValue(messages=[HumanMessage(content="识别")]))
    assert excinfo.value.detail.code == "AUTH_FAILED"


def test_vision_provider_rejects_model_mismatch():
    body = {
        "object": "chat.completion",
        "id": "req-1",
        "model": "other-model",
        "choices": [{"finish_reason": "stop", "message": {"content": "番茄"}}],
    }
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
    provider = HttpVisionProvider(MODEL_URL, "sk", client=client)
    image = AGENTS_ROOT / ".local/deploy-test/media/image.jpg"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(IMAGE)
    with pytest.raises(AgentFailure) as excinfo:
        provider.describe(image, ChatPromptValue(messages=[HumanMessage(content="识别")]))
    assert excinfo.value.detail.code == "MODEL_MISMATCH"


@pytest.mark.parametrize(("raw", "expected_mime"), [
    (b"\xff\xd8\xfffixture", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\nfixture", "image/png"),
    (b"RIFF\x00\x00\x00\x00WEBPfixture", "image/webp"),
])
def test_vision_provider_uses_content_mime_not_filename(tmp_path, raw, expected_mime):
    seen = {}

    def handler(request):
        seen["data_url"] = json.loads(request.content)["messages"][0]["content"][0]["image_url"]["url"]
        return httpx.Response(401)

    image = tmp_path / "misleading.jpg"
    image.write_bytes(raw)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = HttpVisionProvider(MODEL_URL, "sk", client=client)
    with pytest.raises(AgentFailure) as excinfo:
        provider.describe(image, ChatPromptValue(messages=[HumanMessage(content="识别")]))
    assert excinfo.value.detail.code == "AUTH_FAILED"
    assert seen["data_url"].startswith(f"data:{expected_mime};base64,")


def test_http_connection_embed_uses_bridge_body():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        payload = {"output": {"embeddings": [{"text_index": 0, "embedding": [0.1] * 1024}]}}
        return httpx.Response(200, json=payload)

    connection = BailianHttpConnection(MODEL_URL, "sk", client=httpx.Client(transport=httpx.MockTransport(handler)))
    connection.call("embed", model="qwen3.7-text-embedding-flash", dimensions=1024,
                    texts=["番茄"], text_type="query", instruct="按条件检索")
    assert seen["url"].endswith("/api/v1/services/embeddings/text-embedding/text-embedding")
    assert seen["body"]["parameters"] == {"dimension": 1024, "text_type": "query", "instruct": "按条件检索"}
    assert seen["body"]["input"] == {"texts": ["番茄"]}


def test_http_connection_inspects_and_rejects_unknown_action():
    connection = BailianHttpConnection(MODEL_URL, "sk", client=media_client())
    assert connection.inspect()["endpoint"] == MODEL_URL
    with pytest.raises(AgentFailure) as excinfo:
        connection.call("remove-all")
    assert excinfo.value.detail.code == "BAILIAN_BRIDGE_FAILED"


def test_http_connection_rejects_embed_model_drift():
    connection = BailianHttpConnection(MODEL_URL, "sk", client=media_client())
    with pytest.raises(AgentFailure) as excinfo:
        connection.call("embed", model="other", dimensions=1024, texts=["a"], text_type="document")
    assert excinfo.value.detail.code == "INVALID_MODEL_REQUEST"


# --- 工厂 -------------------------------------------------------------------


def test_factory_assembles_runtime_without_optional_entries(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    runtime, authorize = build(Settings.from_env(base_env()))
    assert sorted(runtime.tools.enabled) == ["analyze", "recognize"]
    assert runtime.commit_night is None
    assert callable(authorize)
    with pytest.raises(AgentFailure) as excinfo:
        authorize(Invocation(entry="R02", input={}), {"headers": {}})
    assert excinfo.value.detail.code == "PLATFORM_IDENTITY_MISSING"


def test_factory_surfaces_adapter_construction_errors():
    with pytest.raises(SettingsError, match="构造失败"):
        build(Settings.from_env(
            base_env(AGENTFRIDGE_PLANNING_SERVICES="fridge_agents.deploy.media:checked_host")
        ))


def test_factory_rejects_unknown_adapter_target(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    with pytest.raises(SettingsError, match="无法加载"):
        build(Settings.from_env(base_env(AGENTFRIDGE_PLANNING_SERVICES="no_such_module:build")))
