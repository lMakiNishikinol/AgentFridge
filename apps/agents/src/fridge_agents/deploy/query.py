"""普通查询处理器：T01 授权上下文 + DeepSeek 纯文本回答。

主图通过装配的结构化 supervisor 将普通查询路由到 `query`，未装配处理器时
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
    "你是家用智能冰箱助手，回答用户关于这台冰箱的问题。\n"
    "要求：\n"
    "1. 用中文直接回答，简短（两三句以内），不要 JSON、不要代码块、不要 Markdown 标题。\n"
    "2. 库存、营养、家庭画像这类事实只能来自下面的授权上下文；上下文里没有的，用一句话说明"
    "（例如「这个我这边没有记录」），不要编造数量、营养值或画像。\n"
    "3. 问到你自己时可以直接回答：我是这台冰箱的助手，看得到冰箱库存和家庭设置，能帮你查库存、"
    "想菜谱、记忌口；具体用哪个模型由这个家庭的管理员在设置里配置，不对外报模型名。\n"
    "4. 回答里不要出现「暂无数据」这类占位词，也不要复述本段规则。\n"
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
    from datetime import datetime, timedelta, timezone

    today = (
        datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    )
    return (
        INSTRUCTION
        + f"\n今天是 {today}（UTC+8）。算“还能放几天/剩几天”就用这个日期减去到期日。\n"
        + "纯知识问题（例如食物还能不能吃、怎么保存）最多三句话、120 字以内，先给结论再给一句理由；"
        "不要展开多段科普，也不要提画像/档案/家庭记录。\n"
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
