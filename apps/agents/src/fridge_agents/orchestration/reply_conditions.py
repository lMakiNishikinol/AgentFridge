"""从补答原话里取回当次条件。

后端每轮都新建 task，只把 `reply_to_request_id` 和用户原话传进来；当次条件
（人数、餐次、忌口）在这个补答轮没有结构化字段，因此按最保守的规则从原话里取，
取不到就不写该键，交给规划节点继续补问。
"""

import re

_SERVINGS = (
    (re.compile(r"([一二两三四五六七八九十])\s*个?人"), {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}),
    (re.compile(r"(\d{1,2})\s*个?人"), None),
)
_MEAL_TIMES = (
    ("早餐", ("早餐", "早饭", "早上")),
    ("午餐", ("午餐", "午饭", "中午")),
    ("晚餐", ("晚餐", "晚饭", "晚上")),
    ("夜宵", ("夜宵", "宵夜")),
)
_EXCLUSION = re.compile(r"(?:忌口|不吃|过敏|不能吃|避开)[:：是为]?\s*([^，。；;\s]+(?:[、,，和及][^，。；;\s]+)*)")
_NO_EXCLUSION = ("没有忌口", "无忌口", "不忌口", "都可以", "随便", "没忌口", "没有不能吃")


def _servings(text: str) -> int | None:
    for pattern, table in _SERVINGS:
        match = pattern.search(text)
        if match is None:
            continue
        token = match.group(1)
        if table is not None:
            return table.get(token)
        value = int(token)
        return value if 1 <= value <= 99 else None
    return None


def _meal_time(text: str) -> str | None:
    for name, words in _MEAL_TIMES:
        if any(word in text for word in words):
            return name
    return None


def _excluded(text: str) -> list[str] | None:
    if any(word in text for word in _NO_EXCLUSION):
        return []
    match = _EXCLUSION.search(text)
    if match is None:
        return None
    parts = re.split(r"[、,，和及\s]+", match.group(1))
    items = [item.strip() for item in parts if item.strip()]
    return items or None


def parse_conditions(text: str) -> dict:
    """只返回能确定的键；取不到的键不写，规划节点会继续补问。"""
    if not isinstance(text, str) or not text.strip():
        return {}
    conditions = {}
    servings = _servings(text)
    if servings is not None:
        conditions["servings"] = servings
    meal_time = _meal_time(text)
    if meal_time is not None:
        conditions["meal_time"] = meal_time
    excluded = _excluded(text)
    if excluded is not None:
        conditions["excluded_foods"] = excluded
    return conditions
