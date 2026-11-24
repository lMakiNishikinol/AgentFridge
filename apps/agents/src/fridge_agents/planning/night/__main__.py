"""python -m fridge_agents.planning.night 的离线入口。"""

import argparse
import json
from pathlib import Path

from fridge_agents.planning.night.demo import run_fixture


def main():
    parser = argparse.ArgumentParser(
        description="⑤离线偏好提取，不调用真实模型或数据库"
    )
    parser.add_argument(
        "--fixture", type=Path, default=Path(__file__).with_name("example.fixture.json")
    )
    parser.add_argument(
        "--scenario",
        choices=["text", "no-change", "withdrawn", "conflict", "same-day", "replay"],
        default="text",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            run_fixture(args.fixture, args.scenario), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
