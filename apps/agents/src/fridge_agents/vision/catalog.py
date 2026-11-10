"""①局部目录消费；查询和权威 DTO 解码由可信调用层注入，不导入后端。"""

from collections.abc import Callable
from typing import Literal

from pydantic import Field

from fridge_agents.vision.schemas import StrictModel, VisionResult


class CatalogLookup(StrictModel):
    food_index: int = Field(ge=0)
    query_name: str
    lookup_status: Literal["not_queried", "succeeded", "failed"] = "not_queried"
    match_status: Literal["matched", "ambiguous", "unmatched"] | None = None
    catalog_result: dict | None = None
    error_code: str | None = None


def lookup_foods(observation: VisionResult, *, query: Callable | None = None,
                 decode: Callable | None = None, locale: str = "zh-CN") -> list[CatalogLookup]:
    """返回独立附加结果，不改观察、R01、名称、数量或视觉 status。

    query(name=..., locale=...) 返回已解封装的目录正文。
    decode 为调用层注入的 CatalogResult.model_validate 等函数；不得省略，
    HTTP envelope、鉴权、家庭隔离、超时均由 query 所在可信调用层负责。
    """
    # 重新校验，不能信任调用后被直接修改过的可变 Pydantic 实例。
    value = VisionResult.model_validate(observation.model_dump())
    if value.error is not None:
        return []
    results = []
    for index, food in enumerate(value.foods):
        entry = CatalogLookup(food_index=index, query_name=food.raw_model_name)
        results.append(entry)
        if query is None or food.status != "identified":
            continue
        if decode is None:
            entry.lookup_status, entry.error_code = "failed", "CATALOG_DECODER_REQUIRED"
            continue
        try:
            raw = query(name=food.raw_model_name, locale=locale)
        except Exception:
            # 不把服务异常或认证详情写入观察；失败不是无匹配。
            entry.lookup_status, entry.error_code = "failed", "CATALOG_QUERY_FAILED"
            continue
        try:
            payload = decode(raw).model_dump(mode="json")
            candidates = payload["candidates"]
            count = len(candidates)
            expected = "unmatched" if count == 0 else "matched" if count == 1 else "ambiguous"
            if payload["query"] != food.raw_model_name or payload["status"] != expected:
                raise ValueError("查询关联或候选状态错误")
            ids = [candidate["food_id"] for candidate in candidates]
            if any(not isinstance(key, str) or not key.strip() for key in ids) or len(set(ids)) != count:
                raise ValueError("目录候选必须有真实返回的非重复 ID")
            entry.catalog_result = payload
            entry.lookup_status, entry.match_status = "succeeded", expected
        except Exception:
            entry.lookup_status, entry.error_code = "failed", "INVALID_CATALOG_RESULT"
    return results
