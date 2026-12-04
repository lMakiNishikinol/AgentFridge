# 主图接线与恢复交付（第一阶段）

> 2026-12-03 更新。状态：评审中。范围：③④主图装配、当次条件、唯一 HITL 与本地状态恢复；真实业务链路未验收。

日期：2026-12-03。Refs #74、#65、#51。基点为已合并 A 复审的 main `387b461637e4c8b6fac8a08109ae5c427555adbe`；任务分支 `feat/c-main-planning-integration-20261203`。遵循 [A 的接线包](../../../../../../docs/协作/智能体/交付/C_接线联验_20261203/README.md)。本轮交付运行时装配及确定性验收，不代表真实模型、业务事务或云端发布验收。

2026-12-04 补答修复：④核对当前回合的授权、身份和版本后，读取同一用餐任务中仍有效的当次偏好和忌口。补答清淡时保留前轮的鸡蛋限制，独立进程重启后也适用。明确纠正或清空须引用被替代的当次事实。家庭设置仍由可信画像提供，新任务使用自己的访谈账本。下文的首轮传递策略和测试数字保留作历史记录。[A 的整餐交接](https://github.com/lMakiNishikinol/AgentFridge/blob/c156dbd989dde4d6414eb6fa73286f48c692ad0d/C_%E7%BB%93%E6%9E%84%E5%AE%A1%E6%9F%A5%E4%B8%8E%E6%94%B9%E8%BF%9B%E4%BA%A4%E6%8E%A5%E5%8C%85_20261204.md)

## 已接通的路径

```mermaid
flowchart TD
  ROUTE[PlanningIntentRouter] --> HEALTH[health：每轮授权T01]
  ROUTE --> MEAL[meal：当前授权T01]
  HEALTH --> INTERVIEW[HealthInterview.advance / refresh]
  INTERVIEW --> SAVE[主图 checkpoint 保存完整JSON]
  SAVE --> WAIT[唯一 wait_for_reply / interrupt]
  WAIT --> VALIDATE[当前回合、家庭、会话、ID及版本核验]
  VALIDATE --> HEALTH
  SAVE --> BIND[本轮约束及来源绑定]
  BIND --> MEAL
  MEAL --> WORKFLOW[MealPlanningWorkflow]
  WORKFLOW --> DRAFT[旧契约常规草稿 / 扩展图内结果]
```

- `build_planning_services` 将已有结构化意图路由、访谈和用餐工作流装配进实际 `build_main_graph`。自动混合请求和显式 composite 都是 health→meal；纯咨询不强制建档。
- 新路径不使用 `MainInput.context` 作为授权读取。每个新回合/③④分支调用注入的 T01 端口，检查 RunScope、context、画像版本及调用前后执行期限。T01 错误和检索错误原样失败，不换成空数据成功。
- `MainState.planning_state` 只存 JSON：身份、逐消息原输入、完整 InterviewState、逐轮读取版本/上下文哈希、当次绑定和④工作流结果。原文不拼成一条访谈消息；原 request/invocation、范围确认、纠正关系、预览和调用回执均保留。既有 FileCheckpointSaver 无需放宽反序列化白名单。
- 唯一等待点仍是主图 `wait_for_reply`；③无嵌套 interrupt。MainReply 沿用当前 reply_to_request_id、家庭/任务/会话与输入版本校验。完成响应精确重放不再调用模型或端口；旧回合、重复ID异内容和不同家庭补答拒绝。
- profile_version 沿用公共 Version，可为0。主图 RunScope.input_version 可从0开始，访谈内部计数显式映射为 `scope.input_version + 1`，原计数留在 turns。④使用 RunScope 原计数，LeftoverEvidence/PreparationCheck/ReviewEvidence 同步接受严格非负整数，不修改公共 Schema。
- 只把本条消息的 current 偏好/限制交④，核对当前身份、输入版本、上下文和画像版本。长期差异仅保留在预览，不能写成正式家庭设置；每轮重新产生当次约束，不自动继承③上一轮的 current 结果。
- ③与④之间画像版本变化或明确设置在同版本下发生变化均拒绝沿用当次绑定。扩展无解说明具体问题；缺项继续交唯一等待点补问，不把无候选写成已生成可确认方案。
- 画像0→1时先 refresh。若新版本改变当前问题或产生冲突，保存刷新后的状态并补问；旧问题的回答保留在原输入账本，不冒充新问题的确认，也不调用④。
- 常规菜谱可继续生成旧契约草稿；扩展候选保留完整输出和生成回执。多消息/新配方公共转换未冻结，扩展输出不转换为旧 ProposalCreate，不用 digest 冒充 proposal_hash，不提供确认资格。

## 装配接口与配置

配置 `AGENTFRIDGE_PLANNING_SERVICES=受控模块:create_services`。该无参工厂必须返回含 `planning` 的 MainServices；与旧 `AGENTFRIDGE_MEAL_SERVICES` 互斥，未配置保留原行为。配置项不携带密钥；模型和工具凭据继续由受控模型/端口管理。

工厂中调用：

```python
from fridge_agents.planning.integration import build_planning_services

# model: StructuredModel；例如 LangChainStructuredModel(调用层已配置的ChatModel)
# read_context(MealInput) -> PlanningContext / ScopedRead[ContextResult]
# search(MealInput, query) -> ScopedRead[RecipeSearchData]
# workflow: MealPlanningWorkflow，沿用现有生成与制作核验策略
services = build_planning_services(model, read_context, workflow, search)
```

T01 可复用 `deploy.factory.make_read_context(settings)`，它沿既有 ToolExecutor 的身份与回执协议读取真实业务上下文。若 A 有授权默认参考，可返回 `PlanningContext.default_reference`；正式 T01 目前未提供该字段时留空，不能补造默认画像或数值目标。此接口不是新增 HTTP 参数。

`conditions.c_planning` 沿用严格 MealConditions：人数/厨具等必要条件由调用层提供或在原任务补问后补齐；自然语言转人数/器具尚未新增模型抽取器。`conditions.c_workflow` 是图内控制，包含 action（message/pause/resume/skip/preview）、mode（new/reheat/remix）和严格布尔 innovation；动作应由当前消息的调用层明确设置。本文不把这些字段宣称为已发布的 R02 对外参数。

第一阶段拒绝装配带 web 的工作流（`WEB_PERSISTENCE_NOT_BOUND`）。下一阶段须先接稳定操作账本、预算与持久化端口，再启用实际 Search/Extract。不能将本地 fixture 放入生产工厂。

## 复跑步骤

在本 PR 分支的仓库根目录，使用 Python3.12。若环境尚未安装，先执行 planning/README 的本地包安装步骤。确认导入位置属于当前检出，避免旧 editable 环境误测旧源码。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = "$PWD/apps/agents/src;$PWD/packages/bridge-contracts/src;$PWD/packages/nutrition-core/src"
New-Item -ItemType Directory -Force 'apps/agents/.local' | Out-Null
apps/agents/.venv/Scripts/python.exe -c "import fridge_agents.planning.integration as p; print(p.__file__)"
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role C
apps/agents/.venv/Scripts/python.exe -B -m pytest apps/agents/tests/test_planning_integration.py -q --basetemp apps/agents/.local/c74-replay
apps/agents/.venv/Scripts/python.exe -B -m pytest apps/agents/tests packages/nutrition-core/tests -q --basetemp apps/agents/.local/c74-all
```

使用本机已有 Python 时仅替换命令中的解释器，不删除 PYTHONPATH 检查。上述脚本运行的模型、T01、检索和制作数据全部是固定离线替身，不发外部请求。真实子进程恢复用例通过独立 Python 进程执行首问、两次补答及回执重放，不仅是重建一个内存对象。

## 给 A 的交接

1. 审查本轮主图及部署适配，重点核对原始身份、input_version 映射、画像0→1刷新和唯一等待节点；复跑上述命令，非作者审查后仅由 A 合并。
2. 通过受控工厂注入真实模型、T01与检索服务；核对固定家庭/会话授权、当前等待回合和执行期限。提供版本0、新版本、工具失败/未知的脱敏真实 Trace。实际工具/模型版本与凭据权限由 A 记录，不把离线结果当成这项通过。
3. 冻结默认参考和多消息来源、新配方及实验提案表达，连同 Schema、消费者、T04/T05/W11与正反样例更新。冻结后 C 再补正式转换器；目前扩展候选禁用确认。
4. 负责 worker 租约、事务/回执对账和 ToolExecutor 真实读取语义。文件 checkpoint 只保证本地已保存状态恢复，不解决外部调用成功但 checkpoint 尚未落盘的窗口，也不保证多进程同时执行一次。
5. 后续接只读联网的稳定账本、预算和 DNS/重定向边界，再做实验/历史/撤销事务、PostgreSQL/T07、调度和 AgentArts。当前无发布版本或线上验收记录。
6. 当前会话未提供 AOCI MCP 工具；请在具备当前规则/Guide的环境对本轮稳定改动维护正式索引。C未手工改写 aoci.code.txt 或伪造认知收据。

## 给 B 的交接

1. 在本任务 PR 的准确提交上独立复跑 `test_planning_integration.py`，记录实际结果；重点看混合请求限制先于④筛选、个人偏好没有变成全家设置、跨进程恢复后模型不重复调用。
2. 提供②真实熟菜批次的 lot_id、inventory_version、原保存起点、适用模式/时限和缺项/不可用/变化对照，核对 C 的 LeftoverEvidence 映射；复热或改造不能重置保存起点。
3. 配合 A 核对精确候选 PreparationCheck：candidate_hash、context_hash、input_version、判定来源与时效，分别验证可用、缺项、拒绝和版本改变。此端口未接真实结果前，不以默认通过替代。

## 验证记录

环境为 Windows、Python3.12.16；实际导入来自本任务独立检出。模型、T01和检索均为固定离线替身。

| 范围 | 实际结果 | 本机日志（不入库） |
| --- | --- | --- |
| A 指定接入基线四文件 | 74 passed / 7.16s | apps/agents/.local/c74-baseline.log |
| 首轮新增集成 | 9 passed、1 failed；发现④输入版本0边界，修复后复跑 | apps/agents/.local/c74-integration.log |
| 主图/部署定向复跑 | 41 passed / 13.40s | apps/agents/.local/c74-integration2.log |
| 第一轮全量 | 977 passed、3 skipped / 110.11s | apps/agents/.local/c74-full.log |
| 最后画像内容变化及相关定向复跑 | 114 passed / 18.12s | apps/agents/.local/c74-final-targeted.log |
| 最终全量：agents + nutrition-core | **978 passed、3 skipped / 83.31s** | apps/agents/.local/c74-final-full.log |
| Ruff 新装配/配置/测试、差异空白与变更文档链接 | 通过；模块 README 已登记 | 复跑命令及源码见本文件 |
| wheel 标准安装后包外导入 | 新集成模块、版本0及 Skill读取通过 | apps/agents/.local/c74-dist、c74-package |

wheel SHA256：`ba27ad5d9aab2288ecb449c5a358d7405d7cd16eee87ba649e9384598a6d23b3`。最初直接从wheel ZIP读取 Skill 因既有 Path 文件读取方式失败；已按标准安装到隔离目标后重新验证，不把ZIP读取失败计为通过。三个SDK相关跳过仍未覆盖，不计通过。各轮有重复用例，不能相加；此前 A 的957/3和 C 原分支924/3均不是本轮运行结果。

上传前远端 main 已推进至 `07b5ddf48fb4f5702dcc0670b59792fa807d8f64`。对比其相对本任务基点的变更，没有与本轮修改文件重叠；按 C 不自行跨分支合并的协作规则保留任务基点，由 A 在合并时纳入最新主干并复跑。上述全量数字只对应本任务树，未冒充更新后主干集成结果。

回退：移除新 PLANNING_SERVICES 配置可回到旧入口；未配置时不会启用新路径。不要在存在新访谈 checkpoint 的任务中热切换到旧处理器继续回答；先保留任务状态，再由 A 终止/新建任务或提供兼容恢复策略。本轮没有业务数据迁移。
