"""①隔离验证启动器：不安装依赖，核实源码位置，缓存／临时文件全部留在本 worktree。"""

import os
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[3]
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(root / "apps/agents/src"), str(root / "packages/bridge-contracts/src")]
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    from fridge_agents.config import Workspace
    workspace = Workspace(root)
    workspace.configure_process()
    (root / ".local/vision-quality").mkdir(parents=True, exist_ok=True)
    import fridge_agents
    import fridge_bridge
    for package in (fridge_agents, fridge_bridge):
        path = Path(package.__file__).resolve()
        if not path.is_relative_to(root):
            raise RuntimeError("实际导入的源码不在本 worktree")
        print(path)

    import pytest

    class IsolatedEnvironment:
        def pytest_sessionstart(self, session):
            # 兼容旧 conftest 的固定层级定位；加载后恢复本 worktree 的进程目录。
            workspace.configure_process()

    return pytest.main([
        str(root / "apps/agents/tests"),
        f"--basetemp={root / '.local/vision-quality/pytest'}", "-q",
    ], plugins=[IsolatedEnvironment()])


if __name__ == "__main__":
    raise SystemExit(main())
