"""普通查询处理器：T01 授权上下文 + DeepSeek 纯文本回答。

主图把普通查询路由到 `query`（`orchestration/main.py::select_route`），未装配处理器时
只会返回固定澄清句。本模块只做“读上下文 → 问模型 → 给回复”，不产出草稿、不补问，
所以 `PlanningResult` 里只有 `reply` 或读取失败时的 `error`。
"""

import json
from collections.abc import Callable

from fridge_bridge.business import ContextResult

from fridge_agents.orchestration.health import ChatClient
from fridge_agents.orchestration.main import MainInput
from fridge_agents.orchestration.meal import MealInput, RetrievalPlan, ScopedRead
from fridge_agents.orchestration.prompts import REPLY_DISCIPLINE
from fridge_agents.orchestration.tools import PlanningResult

INSTRUCTION = (
    "你是智能冰箱助手，只能依据下面 T01 授权上下文里的真实数据回答用户问题。\n"
    "要求：\n"
    "1. 用中文直接回答，简短（两三句以内），不要 JSON、不要代码块、不要 Markdown 标题。\n"
    "2. 只使用上下文里真实存在的数据；上下文没有的内容（家庭设置、历史摘要，或标记为"
    "缺失的字段）必须明确说“暂无数据”，不要编造库存、画像或营养数值。\n"
    + REPLY_DISCIPLINE
    + "\n"
)


def _context_text(context: ContextResult) -> str:
    """只放进真实读到的数据；库存按名称、数量与有效期收敛，不整段搬 DTO。"""
    payload = {
        "库存": [
            lot.model_dump(
                mode="json", include={"name", "quantity", "unit", "category", "expires_at"}
            )
            for lot in context.inventory
        ],
        "画像": context.profile.model_dump(mode="json"),
        "缺失字段": context.missing_fields,
    }
    return json.dumps(payload, ensure_ascii=False)


def _prompt(value: MainInput, context: ContextResult) -> str:
    return (
        INSTRUCTION
        + "\n用户问题："
        + value.request.query
        + "\n授权上下文（JSON）：\n"
        + _context_text(context)
    )


def build_query_handler(
    read_context: Callable[[MealInput], ScopedRead[ContextResult]], *, chat: ChatClient
) -> Callable[[MainInput], PlanningResult]:
    """装配主图 `query` 分支：本轮已带上下文就直接用，缺失时才走 T01 读取。"""

    def answer(value: MainInput) -> PlanningResult:
        context = value.context
        if context is None:
            read = read_context(
                MealInput(
                    request=value.request,
                    scope=value.scope,
                    # 查询只读本轮上下文，不需要事先的检索参数。
                    retrieval=RetrievalPlan(mode="dependent"),
                    conditions=value.conditions,
                    user_turns=[],
                )
            )
            if read.error is not None:
                return PlanningResult(error=read.error)
            context = read.data
        return PlanningResult(reply=chat(_prompt(value, context)))

    return answer
