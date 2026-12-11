"""装配用户配置的 AgentArts 应用工厂。"""

import importlib
import os

from fridge_agents import observability
from fridge_agents.orchestration.transport.agentarts import create_agentarts_app

# 平台从容器内回环地址探活；SDK 默认绑定容器 IP 会导致 warmup 超时。
DEFAULT_BIND_HOST = "0.0.0.0"
DEFAULT_BIND_PORT = 8080


def main():
    observability.setup()
    factory = os.environ.get("AGENTFRIDGE_RUNTIME_FACTORY", "")
    module, separator, function = factory.partition(":")
    if not separator or not module or not function:
        raise ValueError("请配置 AGENTFRIDGE_RUNTIME_FACTORY=模块名:工厂函数，返回 runtime 和 authorize")
    runtime, authorize = getattr(importlib.import_module(module), function)()
    host = os.environ.get("AGENTFRIDGE_BIND_HOST", DEFAULT_BIND_HOST)
    port = int(os.environ.get("AGENTFRIDGE_BIND_PORT", str(DEFAULT_BIND_PORT)))
    create_agentarts_app(runtime, authorize).run(host=host, port=port)


if __name__ == "__main__":
    main()
