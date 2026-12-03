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
    negatives = (
        r"不要|不用|无需|别|并非|并未|未曾|从未|"
        r"没有(?:说|要求|要|让|同意)|没(?:说|要求|要|让|同意)|不"
    )
    return bool(re.search(terms, quote)) and not re.search(
        rf"(?:{negatives}).{{0,8}}(?:{terms})", quote
    )


def explicit_correction(text: str) -> bool:
    """接收和恢复共用同一保守纠正依据，防止恢复绕过写入时的门禁。"""
    return any(word in text for word in ["纠正", "改为", "不是", "取消", "清空"])
