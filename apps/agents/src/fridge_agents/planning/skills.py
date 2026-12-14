"""读取随 Python 包交付的节点指令，节点名不接受外部路径。"""

from pathlib import Path


def load_skill(name):
    if name not in {
        "household-profile-draft",
        "meal-draft",
        "proposal-review",
        "diet-health-interview",
        "supervisor-reading",
        "profile-summary",
        "meal-exploration",
        "leftover-remix",
        "meal-reheat",
        "reply-discipline",
    }:
        raise ValueError("Unknown planning skill")
    return (Path(__file__).parent / "instructions" / name / "SKILL.md").read_text(
        encoding="utf-8"
    )
