"""固定分派表 T01—T07。

工具到本地业务路径的映射在此封闭：connector 只按本表发请求，不接受命令携带的
任意 URL／SQL／Shell，也不允许云端通过参数改变调用目标。
"""

from dataclasses import dataclass

# 写工具对账入口，按 operation_id 查本地已提交操作
LOOKUP_PATH = "/v1/operations/{operation_id}"


@dataclass(frozen=True)
class ToolRoute:
    """一条工具的本地业务映射。``write`` 决定是否需要 operation_id 与先对账。"""

    code: str
    tool: str
    execute_path: str
    write: bool


ROUTES: tuple[ToolRoute, ...] = (
    ToolRoute("T01", "fridge_context", "/v1/tools/fridge_context", False),
    ToolRoute("T02", "fridge_proposal_create", "/v1/tools/fridge_proposal_create", True),
    ToolRoute("T03", "fridge_proposal_get", "/v1/tools/fridge_proposal_get", False),
    ToolRoute("T04", "fridge_proposal_validate", "/v1/tools/fridge_proposal_validate", False),
    ToolRoute("T05", "fridge_review_record", "/v1/tools/fridge_review_record", True),
    ToolRoute("T06", "fridge_nutrition_estimate", "/v1/tools/fridge_nutrition_estimate", False),
    ToolRoute("T07", "fridge_profile_commit", "/v1/tools/fridge_profile_commit", True),
)

DISPATCH: dict[str, ToolRoute] = {route.tool: route for route in ROUTES}
# 心跳上报的能力集合只取本表，避免把未实现的工具宣告给 relay
CAPABILITIES: tuple[str, ...] = tuple(DISPATCH)


class DispatchError(LookupError):
    """命令的工具不在固定分派表内。"""


def route_for(tool: str) -> ToolRoute:
    try:
        return DISPATCH[tool]
    except KeyError:
        raise DispatchError(f"工具不在固定分派表内：{tool}") from None
