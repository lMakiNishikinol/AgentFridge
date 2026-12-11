"""④本地饮食建议：查询构造、必要条件、真实模型候选内排序与越界拒绝。

全部用假模型与假检索，不打网络。
"""

import json

import httpx
import pytest
from fridge_bridge.business import ContextResult, ProfileSnapshot
from test_orchestration import identity as identity
from test_orchestration import planner_request as planner_request

from fridge_agents.orchestration.meal import (
    MealInput,
    RecipeCandidate,
    RecipeSearchData,
    RetrievalPlan,
    RunScope,
    ScopedRead,
    build_meal_graph,
)
from fridge_agents.orchestration.meal_local import (
    DeepSeekChat,
    _missing_materials,
    build_meal_services,
    build_query,
    check_requirements,
    meal_handler,
)


def chat_stub(payload: dict, prompts: list[str] | None = None):
    """固定返回同一份 JSON 的假模型；可选记录提示词。"""
    text = json.dumps(payload, ensure_ascii=False)

    def chat(prompt: str) -> str:
        if prompts is not None:
            prompts.append(prompt)
        return text

    return chat


def plan_payload(recipe_id: str = "recipe-1") -> dict:
    return {
        "options": [
            {
                "recipe_id": recipe_id,
                "title": "番茄炒蛋",
                "mode": "new",
                "reason": "库存齐全，二十分钟内可完成",
                "ingredients": [{"name": "番茄", "amount": "2个"}, {"name": "鸡蛋", "amount": "3个"}],
                "steps": ["番茄切块", "鸡蛋炒散后与番茄合炒"],
                "missing_ingredients": [{"name": "小葱", "amount": None}],
            }
        ],
        "recommended_recipe_id": recipe_id,
        "gap": None,
    }


@pytest.fixture
def meal_input(planner_request):
    return MealInput(
        request=planner_request,
        scope=RunScope(household_id="house-1", task_id=planner_request.task_id, input_version=1),
        retrieval=RetrievalPlan(mode="parallel", query="两人家常菜"),
        conditions={"servings": 2, "meal_time": "晚餐"},
    )


@pytest.fixture
def meal_context():
    return ContextResult.model_validate(
        {
            "context_id": "context-1",
            "versions": {"inventory_version": 3, "profile_version": 2},
            "inventory": [
                {"lot_id": "lot-1", "name": "番茄", "quantity": "2", "unit": "个", "category": "fresh"},
                {"lot_id": "lot-2", "name": "鸡蛋", "quantity": "4", "unit": "个", "category": "fresh"},
            ],
            "profile": {"explicit": {"excluded_foods": ["花生"]}, "inferred": []},
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )


@pytest.fixture
def candidates():
    return RecipeSearchData.model_validate(
        {
            "items": [
                {
                    "recipe_id": "recipe-1",
                    "recipe": {
                        "name": "番茄炒蛋",
                        "cuisine": "家常菜",
                        "materials": [{"name": "番茄", "amount": "2个"}, {"name": "鸡蛋", "amount": "3个"}],
                        "step": ["番茄切块", "合炒"],
                        "preference": ["umami"],
                    },
                    "source": {"title": "固定样例"},
                    "score": 0.9,
                },
                {
                    "recipe_id": "recipe-2",
                    "recipe": {
                        "name": "菠菜炒蛋",
                        "cuisine": "家常菜",
                        "materials": [{"name": "菠菜", "amount": "300克"}],
                        "step": ["菠菜焯水", "合炒"],
                        "preference": ["mild"],
                    },
                    "source": {"title": "固定样例"},
                    "score": 0.7,
                },
            ],
            "embedding_model": "fixture",
            "embedding_profile": "fixture-v1",
        }
    )


def run_meal(value, context, candidates, chat, calls=None):
    """用假 T01 和假检索跑完整 meal 子图。"""

    def read(request):
        if calls is not None:
            calls.append("context")
        return ScopedRead(scope=request.scope, data=context)

    def search(request, query):
        if calls is not None:
            calls.append(("search", query))
        return ScopedRead(scope=request.scope, data=candidates)

    services = build_meal_services(read_context=read, search=search, chat=chat)
    return build_meal_graph(services).compile().invoke({"input": value})["result"]


def test_parallel_path_joins_t01_context_and_recipe_search(meal_input, meal_context, candidates):
    calls, prompts = [], []
    result = run_meal(meal_input, meal_context, candidates, chat_stub(plan_payload(), prompts), calls)

    # 并行路径预设查询，两路读取都发生一次，再汇合进规划。
    assert [tag for tag in calls if tag == "context"] == ["context"]
    assert [call[1] for call in calls if isinstance(call, tuple)] == ["两人家常菜"]
    assert result.error is None and result.reply
    proposal = result.proposal
    assert proposal.kind == "meal"
    assert proposal.expected_versions == meal_context.versions
    assert [option.option_id for option in proposal.payload.options] == ["recipe-1"]
    assert proposal.payload.recommended_option_id == "recipe-1"
    # 缺料单列，且只来自本轮库存与候选配方的真实差异；模型自报的缺料不采信。
    option = proposal.payload.options[0]
    assert [item.name for item in option.additional_ingredients] == []
    assert ("番茄", "2", "个") == (
        option.ingredients[0].name,
        option.ingredients[0].quantity,
        option.ingredients[0].unit,
    )
    assert ("鸡蛋", "3", "个") == (
        option.ingredients[1].name,
        option.ingredients[1].quantity,
        option.ingredients[1].unit,
    )
    assert "小葱" not in result.reply
    assert len(prompts) == 1 and "recipe-1" in prompts[0] and "recipe-2" in prompts[0]


def test_dependent_path_reads_t01_context_before_recipe_search(meal_input, meal_context, candidates):
    calls = []

    def read(request):
        calls.append("context")
        return ScopedRead(scope=request.scope, data=meal_context)

    def search(request, query):
        calls.append("search")
        # 检索查询只带主食材 + 关键条件关键词：人数/餐次/忌口留在规划提示词里。
        assert "番茄" in query and "鸡蛋" in query
        assert "2人份" not in query and "晚餐" not in query and "忌口" not in query
        return ScopedRead(scope=request.scope, data=candidates)

    value = meal_input.model_copy(update={"retrieval": RetrievalPlan(mode="dependent")})
    services = build_meal_services(read_context=read, search=search, chat=chat_stub(plan_payload()))
    result = build_meal_graph(services).compile().invoke({"input": value})["result"]

    assert calls == ["context", "search"]
    assert result.error is None and result.proposal.kind == "meal"


def test_missing_conditions_ask_before_planning(meal_input, meal_context, candidates):
    def unexpected(*args, **kwargs):
        pytest.fail("必要条件缺失时不应调用模型或检索")

    profile_less = meal_context.model_copy(
        update={"profile": ProfileSnapshot(explicit=None, inferred=[])}
    )
    value = meal_input.model_copy(update={"conditions": {}})

    def read(request):
        return ScopedRead(scope=request.scope, data=profile_less)

    def search(request, query):
        return ScopedRead(scope=request.scope, data=candidates)

    services = build_meal_services(read_context=read, search=search, chat=unexpected)
    result = build_meal_graph(services).compile().invoke({"input": value})["result"]

    # 画像为空时不再拿 excluded_foods 反复补问；只问真正影响可行性的两项。
    assert result.missing_fields == ["servings", "meal_time"]
    assert result.proposal is None and result.reply


def test_no_feasible_candidate_explains_the_gap(meal_input, meal_context, candidates):
    gap = "现有食材没有任何候选菜谱所需的主料，建议先补充主食或蛋白质"
    chat = chat_stub({"options": [], "recommended_recipe_id": None, "gap": gap})

    result = run_meal(meal_input, meal_context, candidates, chat)

    assert result.error is None and result.proposal is None
    assert gap in result.reply and "没有可行方案" in result.reply


def test_model_reference_outside_candidates_is_rejected(meal_input, meal_context, candidates):
    out_of_range = chat_stub(plan_payload("recipe-404"))

    with pytest.raises(ValueError, match="候选之外"):
        meal_handler(meal_input, meal_context, candidates, chat=out_of_range)

    result = run_meal(meal_input, meal_context, candidates, out_of_range)
    assert result.error.code == "MEAL_PLANNING_FAILED" and result.proposal is None


def test_build_query_keeps_retrieval_phrase_short(meal_input, meal_context):
    """检索查询只放主食材 + 关键条件关键词：长句会把相关度压到闸门以下。"""
    query = build_query(meal_input, meal_context)

    assert "番茄" in query and "鸡蛋" in query
    # 人数、餐次、忌口、画像都不进检索文本
    assert "2人份" not in query and "晚餐" not in query and "忌口" not in query
    assert "现有库存" not in query
    assert len(query) <= 2000


def test_missing_materials_are_all_non_stock(meal_context):
    """`ingredients` 只能引用库存批次，其余主辅料（含调味料）都要进补购；清水除外。"""
    item = RecipeCandidate.model_validate(
        {
            "recipe_id": "recipe-3",
            "recipe": {
                "name": "拔丝土豆",
                "materials": [
                    {"name": "土豆", "amount": "500克"},
                    {"name": "食用油", "amount": "适量"},
                    {"name": "白砂糖", "amount": "100克"},
                    {"name": "淀粉", "amount": "适量"},
                    {"name": "熟芝麻", "amount": "少许"},
                    {"name": "生抽", "amount": "1勺"},
                    {"name": "花椒粉", "amount": "少许"},
                    {"name": "清水", "amount": "适量"},
                    {"name": "黄油", "amount": "20克"},
                    {"name": "奶油", "amount": "50毫升"},
                ],
                "step": ["切块", "炸制", "裹糖"],
            },
            "source": {"title": "固定样例"},
            "score": 0.8,
        }
    )

    assert _missing_materials(meal_context, item) == [
        "土豆",
        "食用油",
        "白砂糖",
        "淀粉",
        "熟芝麻",
        "生抽",
        "花椒粉",
        "黄油",
        "奶油",
    ]


def test_complete_conditions_need_no_clarification(meal_input, meal_context):
    assert check_requirements(meal_input, meal_context) is None


def test_deepseek_model_alias_is_not_treated_as_failure():
    """DeepSeek 会把 deepseek-chat 映射成 deepseek-flash，不能按严格相等判失败。"""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "deepseek-chat"
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
            },
        )

    chat = DeepSeekChat(
        "https://api.deepseek.com/v1",
        "test-key",
        model="deepseek-chat",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert chat("本轮提示词") == "{}"
