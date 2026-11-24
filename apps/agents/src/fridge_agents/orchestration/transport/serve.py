"""装配用户配置的 AgentArts 应用工厂。"""

import importlib
import os

from fridge_agents.orchestration.transport.agentarts import create_agentarts_app


def main():
    factory = os.environ.get("AGENTFRIDGE_RUNTIME_FACTORY", "")
    module, separator, function = factory.partition(":")
    if not separator or not module or not function:
        raise ValueError("请配置 AGENTFRIDGE_RUNTIME_FACTORY=模块名:工厂函数，返回 runtime 和 authorize")
    runtime, authorize = getattr(importlib.import_module(module), function)()
    create_agentarts_app(runtime, authorize).run()


if __name__ == "__main__":
    main()
