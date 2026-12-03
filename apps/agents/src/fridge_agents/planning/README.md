# C · ③④⑤与独立复核交付导航

2026-12-03：按 A 接线包推进的第一阶段见[主图接线、复跑与 A/B 交接](audit/main_integration_20261203.md)。提供显式装配入口与唯一 HITL 状态恢复；真实端口/业务事务和 AgentArts 验收仍分开记录。

2026-12-03 再对照 A 的完整清单复核，补齐③范围短答/摘要恢复/刷新回执、④复核外层身份、⑤提取边界及意图回调，逐项状态见[验收覆盖矩阵](audit/acceptance/README.md)。图内测试与 A/B 真实接线分别记录。

2026-12-02 新增③访谈/内部总结接口，见[第一阶段交付](interview.md)。2026-12-03 已实现④复热、剩菜改造、只读搜索探索与新版独立复核的图内工作流，见[④交付、运行及依赖](audit/meal_extensions.md)。旧入口兼容，生产主图及真实端口仍需 A/B 显式装配。

Refs #51、#63、#65。③④首轮基于 main `829e46d`；本轮审计基于 `3acc11c`，说明版本 `c-planning-v2`。
逐项覆盖、真实缺口及本轮验证见 [核查矩阵](audit/README.md)。
本目录保存 C 的③④及独立复核；按用户最新要求，⑤的后续实现也统一放在本目录的 [night/](night/README.md)。
③④首轮对应 PR #52，⑤文本提取对应 Issue #63；门口视觉不在本目录。

按角色查看③或④的单角色视图，共用本包实现，不另建 `agentN/` 目录：

```powershell
$env:PYTHONUTF8=1   # Windows PowerShell 下必须；否则中文 JSON 输出乱码
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.demo --role health
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.demo --role meal
```

（原 `apps/agents/agent3`、`agent4` 目录在合并 [目录结构规约](../../../docs/目录结构规约.md) 时折叠为以上两个 `--role` 入口，见该文件第 6.2 节。）

## 运行和接入

Python 3.12；在仓库根目录安装本地包和开发依赖：

```powershell
uv venv --python 3.12 apps/agents/.venv
uv pip install --python apps/agents/.venv/Scripts/python.exe -e ./packages/bridge-contracts -e ./packages/nutrition-core -e './apps/agents[dev]'
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role C
apps/agents/.venv/Scripts/python.exe -m fridge_agents.planning.demo --fixture apps/agents/examples/c_planning.fixture.json
New-Item -ItemType Directory -Force apps/agents/.local | Out-Null
apps/agents/.venv/Scripts/python.exe -m pytest apps/agents/tests/test_c_planning.py -q --basetemp apps/agents/.local/c-tests
```

演示以 JSON 中的固定时钟重放，资料、模型、保存、T04/T05 和记录全部为内存替身。
输出明确包含 `external_requests=0`、`user_confirmed=false`。
`ready=true` 只表示固定样例走完复核图并等待确认，不表示真实业务审核或写库完成。

代码接入点：

```python
from fridge_agents.planning.health import HealthHandler
from fridge_agents.planning.models import LangChainStructuredModel
from fridge_agents.planning.meal import MealPlanner
from fridge_agents.planning.reviewer import IndependentReviewer
from fridge_agents.planning.turn import apply_current_conditions

# ChatModel 由部署方在本机配置，模型名/权限/密钥不写入资料或模型输入。
# 用支持 with_structured_output 的 LangChain ChatModel；相应平台依赖另行安装/锁定。
health = HealthHandler(LangChainStructuredModel(planner_chat_model))
health_state = health.plan(planner_request, authorized_context)
# 有 error / missing_fields 时先返回失败或在原任务补问。
meal_input = apply_current_conditions(meal_input, health_state)
meal = MealPlanner()
# A 的 MealServices 可直接绑定：
# meal_handler=meal, check_requirements=meal.check_requirements,
# build_query=meal.build_query，默认使用 RetrievalPlan(mode="dependent")。
# 并行路径可用可信请求中已确定的查询，仍走现有 scope/version 汇合校验。
review = IndependentReviewer(
    LangChainStructuredModel(independent_reviewer_chat_model),
    read_context=load_current_authorized_context,
    meal_evidence=load_same_turn_meal_input_and_candidates,
)
# A 的 ReviewServices.review=review；save/validate/review_identity/record 仍由 A 绑定真实工具。
```

健康工具兼容 `health_handler(request, context)`；需要当次条件时使用 `health.plan` 的完整状态，
用 `apply_current_conditions` 在④之前传递。这个步骤须由 A 在 R02 组合请求入口显式装配，
当前 main 缺省装配不被修改，避免无授权/无模型时意外启用能力。
上下文、家庭作用域、执行标识、授权仍由可信包装器处理。
复核必须单独 invocation；`IndependentReviewer` 不创建身份、不调用写工具，输出图内 `ReviewVerdict`。
记录适配由 A 将其映射到相同版本/hash 的 T05 `ReviewRecord`。

## 输入和输出

- ③：`PlannerRequest + ContextResult → HealthExtraction → HealthPayload/PlanningResult`。
  模型只看到用户原话和明确画像，不接触身份、授权、库存或工具端点。
  当次条件单列，长期变更逐字段保留引用，空列表必须有明确清空依据；目标数值不得默认生成。
- ④：`MealInput + ContextResult + RecipeSearchData → PlanningResult(kind=meal)`。
  直接消费 RAG 的 `name/materials/step/preference` 与 `site/url/fetched_at/content_hash`。
  不用余弦 score 覆盖 RAG 已重排的顺序，同分保留候选顺序。
- 复核：`ReviewInput + SavedDraft + ReviewerRequest → ReviewVerdict`。
  重新核对当前库存、来源和条件；逐项对照可行候选和原做法，再启动独立语义调用。
  错身份、版本/hash、失效批次、来源或做法不符、模型失败一律拒绝。

`MealInput.conditions.c_planning` 是 **图内临时输入**，不是新增 T01/Web 契约：

| 字段 | 类型和来源 |
| --- | --- |
| people | 正整数；调用方先用家庭设置，用户当次人数优先覆盖；缺失补问 |
| available_equipment | 字符串列表；缺失补问，空列表表示没有厨具 |
| max_minutes | 可选正整数，本轮时间上限 |
| excluded_foods / preferences | 当次明确条件列表；禁忌与画像合并，只增本轮过滤 |
| pantry | 明确具备的非库存常备食材；同名库存存在时仍须校验批次，不能绕过过期/未知数量 |
| allow_shopping | 显式布尔值，缺省 false；缺料补购单列 |
| recipe_facts | 菜谱 ID → 可信的 required_equipment/minutes/servings |
| history | 已按家庭时区汇总的有效日期、偏好/近期菜谱 ID；effective_inferences 由可信调用层筛选，必须属于当前画像 |
| required_lot_ids | 本轮明确指定的批次；不存在/过期不得偷偷换另一批 |
| leftover_evidence | 可信②适配器按 lot 提供的当前适用证据；旧 new 也不可绕过剩菜门禁 |

`recipe_facts`、家庭设置、有效历史目前缺少公共字段，正式接入须由 A/C 对齐。
调用方必须核验来源、证据有效性和授权，不能直接采用模型生成的这组条件。
缺少资料时补问或失败，不能把固定样例用于生产兜底。

## 样例、验证范围与限制

自动测试覆盖成功草稿、缺人数/器具/可信资料补问、无候选、硬条件失败、补购、
数量未知、过期、六/七有效日（含同日重复）、③当次限制立即进入④、独立复核及待确认流程。
源文件和原话留在脱敏 fixture；`example.org` 和重复摘要都是明确的合成资料，不是公开来源证据。
节点指令在 `instructions/*/SKILL.md`，实际节点通过 `load_skill` 读取。

本轮保守实现直接使用原菜谱步骤，不声称已实现模型自由改写菜谱。
只识别完整、单值、可确定换算的用量；别名/范围/适量不猜，份量与人数不符先补问。
厨具、耗时、份量需要可信资料补齐；没有这些数据时不会生成可确认方案。
营养不在本层推算，缺乏依据时保持未知。
默认软排序配置见 `RankingPolicy`：七天前历史大幅降权，到七天后按可配置的三天窗口渐进增加；
先优先已有食材可完成的方案，组内明确偏好先于历史和其他软分；再综合临期、多样性、历史与耗时。
库存每轮构建一次名称/FEFO/用量索引，不跨请求缓存；不同候选的批次数量分配相互独立。
有效日/证据一致性由 A 汇总核实；⑤文本提取与成熟度聚合见 [night](night/README.md)。
当前画像 inferred 缺有效状态，不能直接全部作为排序依据；有效食物/烹饪推测仅影响软排序，餐时需待本轮时段字段对齐。
无法绑定的历史推测纠正/撤销返回 `inference_ref` 补问，未增加未批准的公共字段。

真实模型、RAG 服务、MCP、数据库、AgentArts 发布与 Trace 均未执行，不能将离线通过写成线上完成。
模型权限、模型/资料版本、工具端点及原始证据在真实联调时由 A/B/C 分别留证。
PR 由 B 复跑固定样例，A 检查公共接线并决定合并。撤回本次包和绑定即可恢复缺省占位行为；无数据库迁移。
