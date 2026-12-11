# agents 智能体源码与 AgentArts 资产

使用 Python、LangChain 和 LangGraph 开发云端智能体。当前 B 已交付两个可独立调用的子图，主编排骨架和五个工具位在 `src/fridge_agents/orchestration/`。调用层、正式业务工具接线和云端部署分别验证。

| 负责人 | 范围 |
| --- | --- |
| A | 主入口与多智能体编排、RAG 知识库、业务契约与接线、⑤本地调度和 T07 写回 |
| B | ①图像识别、②食品分析 |
| C | ③健康画像、④饮食建议、⑤夜间偏好学习，以及独立复核与评测 |

[智能体文档导航](docs/README.md)按使用接线和历史验证分类。

## 目录职责

目录只按**功能模块**划分，不按人员或"第几个智能体"划分。`agent1/`—`agent5/` 这类按编号命名的目录不再设立，新增能力一律加模块；同一能力不得同时存在"模块实现"和"编号目录"两份入口。规则与新增目录的判定见[目录结构规约](docs/目录结构规约.md)。

| 路径 | 放什么 | 不放什么 |
| --- | --- | --- |
| `src/fridge_agents/vision/` | ① 图像识别、边缘单帧适配、目录查询 | ② 的分析与营养规则 |
| `src/fridge_agents/analysis/` | ② 食品分析、剩菜与营养计算；`rag/` 为其资料检索，`rag/js/` 放 Node 桥接 | 编排决策与恢复 |
| `src/fridge_agents/planning/` | ③ 健康画像、④ 饮食建议及其独立复核（由 PR #51 引入） | 图装配、补答恢复 |
| `src/fridge_agents/night/` | ⑤ 夜间偏好学习的批处理入口 | 定时触发与 PostgreSQL 读写（归本地调度与 backend） |
| `src/fridge_agents/orchestration/` | 主图、④ 读取编排、复核图、checkpoint、`AgentRuntime` | 直接对外 I/O |
| `src/fridge_agents/orchestration/transport/` | AgentArts 入口、MCP 与业务工具客户端 | 图内业务判定 |
| `tests/` | pytest，与上面各模块对应 | 真实密钥、真实数据库 |
| `examples/`、`data/` | 固定样例与参考数据 | 可执行脚本 |
| `scripts/` | 可执行的评测、单帧与边端操作脚本 | 被 import 的库代码 |
| `docs/` | 本应用内的开发与验证记录 | 对外接口契约（归仓库 `docs/接口规范/`） |

## 主编排骨架

先用原有 `build_vision_agent` 和 `build_analysis_agent` 装配 B 的两个子图，再将它们传给 `build_orchestration_tools(vision_agent, analysis_agent)`。工具位按入口固定绑定。

| 图构建器 | 调用输入 | 图内结果 |
| --- | --- | --- |
| `build_device_graph(tools)` | `{"input": {"vision": vision_input, "analysis_conditions": conditions}}`。`vision_input` 用 B 的 `VisionInput`，`conditions` 可省略，由可信设备适配器提供已知的重量、保存等事实。 | ①输出 `vision_result`。单一食品具名且已完成必要身份确认时，即使缺件数也调用②，输出 `analysis_result`。已确认剩菜沿用 B 的剩菜分析。新增 `outcome` 汇总本轮 `succeeded`／`waiting_user`／`failed`、缺项和错误，多目标及无明确食品时缺项含 `food_identity`。②校验或调用失败仍保留①观察，异常详情转为脱敏错误。人工补录后的分析可直接调用 `tools.analyze`。 |
| `build_chat_graph(tools)` | `{"input": {"request": planner_request, "route": "health"}}` 或 `route="meal"`。本地由可信调用方选路，`context` 可选。 | ③④输出 `PlanningResult`。回复、补问和失败在 `response` 中映射为 `EntryResponse`。草稿保留在 `result.proposal`，等候业务流程处理。 |
| `build_night_graph(tools)` | `{"request": night_request}`，用共享 `NightRequest`。 | ⑤输出 `NightResult`。偏好推测保留在 `result.inference`，等候受控写回。明确无变更或失败映射为 `RuntimeResponse`。 |

③④⑤目前保留占位，默认返回 `CONTRACT_NOT_ENABLED`。接入 C 的实现时，组装可传入 `health_handler(request, context)`、`meal_handler(request, context)` 或 `night_handler(request)`。`tools.enabled` 表示已绑定的处理函数。原 `build_chat_graph` 保留兼容，新增主程序使用下方的 `build_main_graph` 和 `AgentRuntime`。[主编排程序开发方案](../../docs/方案/专题/主编排程序开发方案.md)

安装项目依赖后，在 `apps/agents` 运行 `python -m pytest tests/test_orchestration.py --basetemp <非 C 盘专用测试目录>`，用离线识图提供方和目录样例验证①②及占位行为。pytest 会清空所指定的测试目录。

设备图的 `finish_device` 汇总流程结果，后续业务适配可由该节点接页面与写回。原始观察继续保存事件、版本和帧引用，当前数据库版本由业务接收端核对。图编译时可注入 checkpointer，测试覆盖②工具内暂停后恢复、原事件①调用一次及含来源 URL 的②结果序列化。正式持久恢复由 worker 与 AgentArts 接线后验收。

## 主入口与④读取编排

`orchestration/main.py` 的 `build_main_graph(tools, services)` 返回未编译的 `StateGraph`，可继续添加节点、条件边及子图，再注入 checkpointer。内置规则 Router 支持普通查询、③、④及④→③复合请求；可用 `MainServices.router` 换成结构化模型路由。普通查询未绑定 `query_handler` 时先澄清意图。真实查询、③④⑤规划及独立复核仍由对应处理函数提供。

`MainInput` 包含既有 `PlannerRequest`、可信 `RunScope(household_id, task_id, input_version)`、可选上下文和当次条件。家庭作用域须由鉴权适配器提供。`MainReply` 要求新请求与调用标识、相同家庭／任务／会话、当前 `reply_to_request_id` 及递增一版的输入。主图使用原生 `interrupt`／`Command`；补答保留历轮原话、合并当次条件并清除旧上下文和未保存草稿，复合请求按新版本重新规划。

`orchestration/meal.py` 的 `build_meal_graph(MealServices(...))` 有两条互斥路径。

| `RetrievalPlan.mode` | 执行与汇合 |
| --- | --- |
| `parallel` | 事先提供查询，同时启动 T01 和菜谱检索；使用多前驱边，两路完成后仅汇合一次。 |
| `dependent` | 先取本轮 T01，核对作用域和必要条件，再构造查询并检索。T01 失败或关键缺项时不检索。 |

两路输出必须匹配同一家庭、任务和输入版本，T01 还须匹配授权 `context_id`。读取失败、缺必要信息、无候选及可选历史缺失分别处理。菜谱草稿须绑定本轮库存／画像版本。

```python
from fridge_agents.orchestration.meal import MealServices, build_meal_graph

meal = build_meal_graph(MealServices(
    read_context=read_context,           # (MealInput) -> ScopedRead[ContextResult]
    search=search,                       # (MealInput, query) -> ScopedRead[RecipeSearchData]
    build_query=build_query,             # (MealInput, ContextResult) -> str
    meal_handler=meal_handler,           # (MealInput, ContextResult, RecipeSearchData) -> PlanningResult
    check_requirements=check_requirements,  # 可省略；返回补问、失败或 None
)).compile()
result = meal.invoke({"input": meal_input})["result"]
```

此读取编排的 `meal_handler` 接收完整候选，属于④的内部规划回调；原五工具工厂的两参数 `meal_handler(request, context)` 继续兼容。生产主图**不再**注入本子图：`deploy/planning_services.py` 默认把 ③④ 装配到 `MainServices.planning`（C 的 `planning.PlanningIntegration`），本子图保留为独立读取编排与离线样例。

## 复核、恢复和外部适配

- `review.py` 提供 `build_review_graph(ReviewServices(...))`，可作为 `MainServices.proposal_graph` 接入。回调依次保存草稿、执行规则、取得可信独立复核调用身份、复核并记录证据。校验同一提案引用／版本／哈希，复核通过项不能超出规则合格项。自动修订最多一次，修订后重新跑两关。每个分支的草稿及结果保存在 `results`／`proposal_results`；默认无复核实现时草稿标为 `draft/blocked`。这些 DTO 为图内接口，未修改公共 T04/T05 机器契约，也未实现 W11 事务。
- `checkpoints.py` 提供本地 `FileCheckpointSaver(Path(...))`，原子保存 checkpoint 与 pending writes，使用具名读取模型和显式序列化允许列表。新建运行时可恢复已汇合的读取和当前补问。扩展自定义状态类型时传入自己的 `serde`。文件目录需放在持久卷；默认内存 saver 仅用于单进程开发。
- `runtime.py` 的 `AgentRuntime` 提供 `plan`、`resume`、`recognize`、`review`、`night`。主图在产生响应的同一 checkpoint 保存逐轮输入与响应。后续补答完成后，重放首轮 `plan` 或任一已处理的 `resume` 返回该轮原响应，同键换内容冲突，补答只消费当前等待回合。恢复时核对原输入锚点，拒绝复用已完成回合的调用标识。旧 checkpoint 可从保留的历史读取实际已完成响应，历史被裁剪时仍需业务层回执。W08 的 HTTP 202 幂等受理回执由后端持久保存，worker 仍须拒绝用旧轮响应推进当前版本。未完成的过期调用不继续执行。进程内按任务加锁，多实例的租约代次、认领和回执去重由业务 worker 提供。
- `orchestration/transport/adapters.py` 的 `RecipeSearchClient` 调用已有 `/v1/recipes/search`；`StreamableMCPClient` 支持本项目业务工具所需的初始化、可选会话头、JSON／SSE 回执及协议版本核对。`ToolExecutor` 在发送前登记稳定 `execution_id`／`operation_id`；未知写入只沿原标识对账，确认 `NOT_STARTED` 才以同一标识重试。`execute(..., reconcile_only=True)` 只读登记及对账结果，确认未开始时也不会发送或登记新的调用。启动时注入端点、令牌和对账函数，每轮使用对应请求／上下文的执行器。
- `night/runner.py` 的 `NightBatchRunner.run_once(requests)` 接收授权证据批，⑤未启用时跳过且不消耗增量。`AgentRuntime.night` 保存提取结果后调用 `commit_night(request, inference)`。写回返回 `OUTCOME_UNKNOWN` 时保持待对账。回调直接抛异常或进程中断，留下推测、`response=None` 和待执行的 `commit_night` 节点时，恢复先持久登记未知结果，再沿原操作对账，复用已提取的推测。`commit_night` 须通过上述 `ToolExecutor` 或等价持久操作日志对账。执行期限内，只有确认 `NOT_STARTED` 才允许原标识重试。期限后可注入只读的 `reconcile_night(request, inference)`，该回调应使用 `reconcile_only=True`，只返回已提交、未开始或仍未知的结果；未配置时保留未知结果。提取期间到期且写回尚未启动时直接返回 `EXECUTION_EXPIRED`。定时触发、PostgreSQL 增量读取与业务事务由本地调度／后端接入。

LangGraph 的[中断与恢复](https://docs.langchain.com/oss/python/langgraph/interrupts)及[图 API](https://docs.langchain.com/oss/python/langgraph/use-graph-api)可用于继续增加审查、人工等待和协作节点。`AgentRuntime.resume` 当前处理主图的用户补答；自定义子图的其他中断须由对应入口扩展恢复协议。

## 本地复现与 AgentArts 镜像

在 `apps/agents` 安装本包及本地公共包后运行，固定样例无模型或业务网络调用，默认③④⑤工具仍未启用。

```powershell
python -m fridge_agents.orchestration.demo --mode parallel --checkpoint-dir .local/demo-parallel
python -m fridge_agents.orchestration.demo --mode dependent --checkpoint-dir .local/demo-dependent
New-Item -ItemType Directory -Force .local | Out-Null
python -B -m pytest tests ../../packages/nutrition-core/tests -q --basetemp "$PWD/.local/tests"
```

并行样例输出 `reads_overlapped=true`，依赖串行输出 `false`。两者以相同固定候选产生待复核草稿，响应为 `draft/blocked`，不是已确认菜谱。pytest 会清理指定的专用测试目录。测试包括①②调用、③④⑤占位、双路完成次序、作用域冲突、关键缺项、无候选、文件恢复、补答重放、复合请求条件更新、独立复核身份／哈希／选项、未知写入对账和夜间恢复。

`agentarts.py` 通过可选依赖 `agentarts-sdk==0.1.10` 装配实际 SDK。安装 `.[dev,agentarts]` 可运行 `/invocations` 的本地 HTTP 测试；没有 SDK 时该项跳过。启动工厂由 `AGENTFRIDGE_RUNTIME_FACTORY=模块:函数` 指定，返回 `(AgentRuntime, authorize)`；本项目的部署工厂目前默认拒绝启动（见下节）。`authorize(Invocation, RequestContext)` 必须校验平台身份及请求归属，绑定可信家庭、工具授权和媒体映射后返回 `Invocation`，不要使用示例中的测试放行函数部署。支持 `R01`、`R02`、`review`、`night`、`resume` 分发；`resume.input` 为 `{original, reply}`。R01 在授权／媒体适配后使用 B 的 `VisionInput`，公共 `VisionRequest` 的媒体下载与解析仍需目标环境提供。

从仓库根构建与验证 Linux 镜像。

```powershell
docker buildx build --platform linux/arm64 -f apps/agents/Dockerfile -t agentfridge-agents:local --load .
docker run --rm agentfridge-agents:local python -m fridge_agents.orchestration.demo --mode parallel --checkpoint-dir /tmp/demo
docker run --rm --env-file apps/agents/deploy.env agentfridge-agents:local python -m fridge_agents.deploy.smoke
```

Dockerfile 的上下文白名单排除 `.env`、`.local`、虚拟环境和缓存。现有依赖快照基于 Windows／Python 3.12，SDK 固定为 0.1.10，SDK 间接依赖尚非带哈希的跨平台锁。目标云架构、SWR 仓库、运行时身份、MCP／RAG 端点和媒体访问配置需在发布时核对。镜像本地验证、AgentArts 发布和真实云地联调分别记录。[SDK 入口文档](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_038.html)

### 部署装配（`deploy` 包）

`deploy.factory` 可供离线装配测试。无参数调用的部署入口默认拒绝启动：平台可信身份、TLS 和检查点持久化尚未完成实际验收，不能以环境变量或静态测试登记表视为已验证。环境变量模板见 [deploy.env.example](deploy.env.example)。

| 模块 | 职责 |
| --- | --- |
| `deploy/settings.py` | 只读环境变量；缺项一次性报全量名字并启动失败，凭据不进 `repr`／日志 |
| `deploy/models.py` | `HttpVisionProvider` 与 `BailianHttpConnection`：把原 Windows 百炼 CLI 换成 HTTPS，端点白名单、请求体与错误码对齐 `bailian_bridge.mjs`，识图复用 `read_completion` |
| `deploy/media.py` | OBS 图片下载：https + 域名白名单 + 大小上限 + SHA-256 校验，落盘到工作区内供识图节点使用 |
| `deploy/auth.py` | `authorize`：平台身份 → 登记 → 入口／作用域／任务／图片授权校验，未登记即拒绝；无放行分支 |
| `deploy/factory.py` | 装配运行图、检查点卷、模型连接与授权；输出 `make_read_context`（T01 读取）供③④注入 |
| `deploy/planning_services.py` | ③④ 正式装配：`PlanningIntegration` + T01 读取 + `/v1/recipes/search` + `WebExplorer`；meal 路由不再依赖旧 `meal_graph` |
| `deploy/tavily_web.py` | ④ 网页扩展的 Tavily Search/Extract 窄端口：超时/非 200 → `unavailable`、空结果 → `no_hits`、命中截断 5 条；密钥只读 `TAVILY_API_KEY` |
| `deploy/smoke.py` | 容器冒烟：只验证配置与装配，不发外部请求、不启动 SDK |

接入规则：

- ③④ 默认走 `deploy/planning_services.py` 的正式装配，不需要注入开关；⑤ 未实现时保持 `CONTRACT_NOT_ENABLED`。需要替换整体装配时用 `AGENTFRIDGE_PLANNING_SERVICES`（`模块:函数`，返回含 `planning` 的 `MainServices`）；⑤ 用 `AGENTFRIDGE_NIGHT_ADAPTER`。不写占位 handler。
- ④ 的网页扩展端口由 `TAVILY_API_KEY`（只从 env 读取，示例见 [deploy.env.example](deploy.env.example)）启用；缺失时保持 `disabled`，检索失败按 `unavailable`/`no_hits` 如实返回，不伪造联网成功、也不把缺 key 写成 `ok`。
- 授权登记必须二选一：`AGENTFRIDGE_REGISTRY_FACTORY`（真实登记）或 `AGENTFRIDGE_DEV_REGISTRY`（联调 JSON，启动时打印警告，不得用于正式演示）。两者皆缺则启动失败。
- 平台身份字段由 `AGENTFRIDGE_IDENTITY_FIELD` 指定；`RequestContext` 的实际字段名须在装好 SDK 后核对，取不到身份即拒绝，绝不匿名放行。字段差异较大时用 `AGENTFRIDGE_IDENTITY_FACTORY` 替换提取逻辑。
- 图片目录必须位于工作区内（`workspace.inside` 会校验），默认 `.local/media`；检查点与工具登记须挂持久卷，且第一阶段实例数固定为 1（文件型 checkpointer 单写者）。

## 已有子图与部署

- 安装、调用与能力范围见[两个子智能体开发说明](docs/两个子智能体开发说明.md)。
- B 的资料检索适配可通过 `--rag-index` 启用，见[RAG 接入与使用](docs/RAG接入与使用.md)。营养与日期按结构化数据计算，知识资料的公共维护由 A 负责。
- 家庭剩菜支持整道熟菜识别、调用方确认和基于保存历史的条件化建议，见[剩菜识别与保存](docs/剩菜识别与保存.md)。
- 测试范围见[提交前检查](docs/提交前检查_20261108.md)。真实熟菜识图准确率、AgentArts 发布及完整云地联调分别记录实际证据。

核心编排的部署目标为 AgentArts。⑤保留独立 `night` 入口，与其他工作流共用运行时。调用层适配、业务鉴权、事务和 PostgreSQL 数据写回由 [backend](../backend/README.md) 负责。

本项目通过公网 MCP、relay 和本地 connector 调用受鉴权工具。部署步骤见[高代码部署与云地联动](../../docs/开发/AgentArts高代码部署与云地联动.md)，功能见[智能体功能需求](../../docs/方案/智能体功能需求.md)，对接见[B/C 交接说明](../../docs/协作/BC开发交接与MCP接入说明.md)。

R01 沿用既有视觉契约。食品分析使用模块独立契约，正式业务工具接线须按公共契约完成适配。跨角色字段、Schema、fixture 和工具包装见[跨业务通信契约 v0.2](../../docs/接口规范/跨业务通信契约_v0.2.md)。共享 `prepare_tool_call` 负责注入可信执行标识，规划与独立复核分别调用。

所有交付先推送任务分支并创建 PR，由非作者复验，仅 A 合并。协作规则见 [CONTRIBUTING](../../CONTRIBUTING.md)。
