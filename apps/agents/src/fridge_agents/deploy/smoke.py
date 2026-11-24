"""容器内冒烟：只验证配置与装配，不启动 SDK、不发任何外部请求。

    docker run --rm --env-file deploy.env agentfridge-agents:dev \
        python -m fridge_agents.deploy.smoke
"""

import json

from fridge_agents.deploy.factory import build
from fridge_agents.deploy.settings import Settings


def summary(runtime, authorize) -> dict:
    return {
        "enabled_tools": sorted(runtime.tools.enabled),
        "main_graph": runtime.main is not None,
        "review_enabled": runtime.reviewer is not None,
        "night_commit_enabled": runtime.commit_night is not None,
        "authorize_callable": callable(authorize),
    }


def main() -> int:
    runtime, authorize = build(Settings.from_env())
    print(json.dumps(summary(runtime, authorize), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
