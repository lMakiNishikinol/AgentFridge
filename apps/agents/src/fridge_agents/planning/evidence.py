"""原话证据片段核验；语义动作由结构化模型声明。"""


def numeric_quote_contains(value: str, quote: str) -> bool:
    """仅验证模型提供的数值文本是原话中的完整token，不解析用户意图。"""
    start = quote.find(value)
    while start >= 0:
        end = start + len(value)
        left_ok = start == 0 or not (
            quote[start - 1].isdigit() or quote[start - 1] in ".+-"
        )
        right_ok = end == len(quote) or not (
            quote[end].isdigit() or quote[end] == "."
        )
        if left_ok and right_ok:
            return True
        start = quote.find(value, start + 1)
    return False
