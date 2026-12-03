"""用于画像原话核验的数字边界；不把数字子串当作目标依据。"""

import re
from decimal import Decimal


def numeric_quote_contains(value: str, quote: str) -> bool:
    """目标须对应完整数字，支持小数等值表达，拒绝 18000 支持 1800。"""
    return any(
        Decimal(token) == Decimal(value)
        for token in re.findall(r"(?<![\d.])[+-]?\d+(?:\.\d+)?(?![\d.])", quote)
    )


def explicit_clear(quote: str) -> bool:
    terms = r"清空|取消所有|不再忌口|没有忌口"
    return bool(re.search(terms, quote)) and not re.search(
        rf"(?:不要|不用|无需|别|并非|没有说|没说|不).{{0,4}}(?:{terms})", quote
    )
