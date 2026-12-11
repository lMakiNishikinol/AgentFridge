"""从业务后端读取模型连接；密钥只在服务端请求之间传递。"""
import os
import httpx
from fridge_agents.errors import AgentFailure


def remote_enabled(env=None):
    values = os.environ if env is None else env
    return bool(values.get("AGENTFRIDGE_MODEL_SETTINGS_URL"))


def remote_connection(purpose, *, client=None):
    url = os.environ.get("AGENTFRIDGE_MODEL_SETTINGS_URL")
    if not url:
        return None
    token = os.environ.get("AGENTFRIDGE_MODEL_SETTINGS_TOKEN", "")
    own = client is None
    client = client or httpx.Client(timeout=10, follow_redirects=False, trust_env=False)
    try:
        response = client.get(url, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        value = response.json()["data"][purpose]
        if not value.get("base_url") or not value.get("model"):
            raise AgentFailure("MODEL_NOT_CONFIGURED", "请在模型设置中配置 API 地址和模型名称")
        return value
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise AgentFailure("MODEL_SETTINGS_UNAVAILABLE", "无法读取模型设置，请检查运行时到业务后端的连接") from exc
    finally:
        if own:
            client.close()


def remote_chat(factory, **options):
    if not remote_enabled():
        return None
    def invoke(prompt):
        value = remote_connection("chat")
        return factory(value["base_url"], value["api_key"], model=value["model"], **options)(prompt)
    return invoke
