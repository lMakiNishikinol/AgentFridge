"""③固定样例入口；共用安装好的 fridge_agents 包。"""

from pathlib import Path

from fridge_agents.planning.entrypoints import run_role

if __name__ == "__main__":
    run_role(
        "health",
        Path(__file__).resolve().parents[1] / "examples/c_planning.fixture.json",
    )
