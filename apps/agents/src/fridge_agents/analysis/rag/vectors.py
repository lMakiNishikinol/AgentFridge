"""小规模索引用标准库计算余弦相似度，避免增加数据库依赖。"""

import math


def validate_vector(vector: list[float], dimensions: int) -> None:
    if len(vector) != dimensions or any(isinstance(x, bool) or not isinstance(x, (int, float))
                                       or not math.isfinite(x) for x in vector):
        raise ValueError("向量维度或数值无效")
    if not any(x != 0 for x in vector):
        raise ValueError("零向量不能用于语义检索")


def cosine(left: list[float], right: list[float]) -> float:
    validate_vector(left, len(right))
    validate_vector(right, len(left))
    # 先缩放再归一化，避免极端有限浮点数的平方溢出。
    a, b = max(abs(x) for x in left), max(abs(x) for x in right)
    left, right = [x / a for x in left], [x / b for x in right]
    value = math.fsum(x * y for x, y in zip(left, right, strict=True))
    norm = math.sqrt(math.fsum(x*x for x in left) * math.fsum(x*x for x in right))
    return max(-1.0, min(1.0, value / norm))
