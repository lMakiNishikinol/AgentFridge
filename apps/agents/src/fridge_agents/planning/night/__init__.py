"""C 的⑤偏好学习，与③④统一归入 planning；批次调度和写回由 A 注入。"""

from fridge_agents.planning.night.preferences import build_night_handler, night_adapter

__all__ = ["build_night_handler", "night_adapter"]
