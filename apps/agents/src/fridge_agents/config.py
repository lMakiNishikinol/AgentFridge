"""集中限制文件路径，并将进程缓存、临时目录放在工作区内。"""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Workspace:
    root: Path

    def __post_init__(self):
        root = self.root.resolve()
        if root.drive.upper() == "C:":
            raise ValueError("工作区不能位于 C 盘")
        if not root.is_dir():
            raise ValueError("工作区目录不存在")
        object.__setattr__(self, "root", root)

    def inside(self, value: str | Path) -> Path:
        """相对路径相对于工作区，而不是命令行当前目录。拒绝目录穿越。"""
        path = Path(value)
        path = (self.root / path).resolve() if not path.is_absolute() else path.resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("输入、输出和启动器必须位于工作区内")
        return path

    def configure_process(self) -> None:
        """在导入 LangChain / Pillow 前调用；不改用户全局配置。"""
        local = self.inside(".local/subagents")
        for key, name in {
            "TEMP": "tmp", "TMP": "tmp", "TMPDIR": "tmp",
            "XDG_CACHE_HOME": "cache", "HF_HOME": "cache/huggingface",
            "APPDATA": "appdata", "LOCALAPPDATA": "localappdata",
            "PIP_CACHE_DIR": "cache/pip", "PYTHONPYCACHEPREFIX": "pycache",
        }.items():
            target = local / name
            target.mkdir(parents=True, exist_ok=True)
            os.environ[key] = str(target)
        # 关闭自动远程追踪；显式部署时由团队另行配置。
        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGCHAIN_TRACING_V2"] = "false"


def find_workspace() -> Path:
    configured = os.environ.get("AGENTFRIDGE_WORKSPACE")
    if configured:
        return Path(configured)
    for parent in Path(__file__).resolve().parents:
        if (parent / "bl.cmd").is_file() and (parent / "AgentFridge").is_dir():
            return parent
    raise ValueError("请用 --workspace 指定项目工作区")
