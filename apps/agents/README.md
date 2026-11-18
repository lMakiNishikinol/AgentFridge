# agents 智能体源码与 AgentArts 资产

使用 Python、LangChain 和 LangGraph 开发云端智能体。当前 B 已交付两个可独立调用的子图，主编排骨架和五个工具位在 `src/fridge_agents/orchestration/`。调用层、正式业务工具接线和云端部署分别验证。

| 负责人 | 范围 |
| --- | --- |
| A | 主入口与多智能体编排、RAG 知识库、业务契约与接线、⑤本地调度和 T07 写回 |
| B | ①图像识别、②食品分析 |
| C | ③健康画像、④饮食建议、⑤夜间偏好学习，以及独立复核与评测 |

## 主编排骨架

先用原有 `build_vision_agent` 和 `build_analysis_agent` 装配 B 的两个子图，再将它们传给 `build_orchestration_tools(vision_agent, analysis_agent)`。工具位按入口固定绑定。

| 图构建器 | 调用输入 | 图内结果 |
| --- | --- | --- |
| `build_device_graph(tools)` | `{"input": {"vision": vision_input, "analysis_conditions": conditions}}`。`vision_input` 用 B 的 `VisionInput`，`conditions` 可省略，由可信设备适配器提供已知的重量、保存等事实。 | ①输出 `vision_result`。单一食品具名且已完成必要身份确认时，即使缺件数也调用②，输出 `analysis_result`。已确认剩菜沿用 B 的剩菜分析。新增 `outcome` 汇总本轮 `succeeded`／`waiting_user`／`failed`、缺项和错误，多目标及无明确食品时缺项含 `food_identity`。②校验或调用失败仍保留①观察，异常详情转为脱敏错误。人工补录后的分析可直接调用 `tools.analyze`。 |
| `build_chat_graph(tools)` | `{"input": {"request": planner_request, "route": "health"}}` 或 `route="meal"`。本地由可信调用方选路，`context` 可选。 | ③④输出 `PlanningResult`。回复、补问和失败在 `response` 中映射为 `EntryResponse`。草稿保留在 `result.proposal`，等候业务流程处理。 |
| `build_night_graph(tools)` | `{"request": night_request}`，用共享 `NightRequest`。 | ⑤输出 `NightResult`。偏好推测保留在 `result.inference`，等候受控写回。明确无变更或失败映射为 `RuntimeResponse`。 |

③④⑤目前保留占位，默认返回 `CONTRACT_NOT_ENABLED`。接入 C 的实现时，组装可传入 `health_handler(request, context)`、`meal_handler(request, context)` 或 `night_handler(request)`。A 可先注入固定 `meal_handler` 验证编排。先运行图构建器，再调用 `.compile()`。正式 Router、worker、复核与业务写回待接线。[主编排程序开发方案](../../docs/方案/专题/主编排程序开发方案.md)

安装项目依赖后，在 `apps/agents` 运行 `python -m pytest tests/test_orchestration.py --basetemp <非 C 盘专用测试目录>`，用离线识图提供方和目录样例验证①②及占位行为。pytest 会清空所指定的测试目录。

设备图的 `finish_device` 汇总流程结果，后续业务适配可由该节点接页面与写回。原始观察继续保存事件、版本和帧引用，当前数据库版本由业务接收端核对。图编译时可注入 checkpointer，测试覆盖②工具内暂停后恢复、原事件①调用一次及含来源 URL 的②结果序列化。正式持久恢复由 worker 与 AgentArts 接线后验收。

## 已有子图与部署

- 安装、调用与能力范围见[两个子智能体开发说明](docs/两个子智能体开发说明.md)。
- B 的资料检索适配可通过 `--rag-index` 启用，见[RAG 接入与使用](docs/RAG接入与使用.md)。营养与日期按结构化数据计算，知识资料的公共维护由 A 负责。
- 家庭剩菜支持整道熟菜识别、调用方确认和基于保存历史的条件化建议，见[剩菜识别与保存](docs/剩菜识别与保存.md)。
- 测试范围见[提交前检查](docs/提交前检查_20261108.md)。真实熟菜识图准确率、AgentArts 发布及完整云地联调分别记录实际证据。

核心编排的部署目标为 AgentArts。⑤保留独立 `night` 入口，与其他工作流共用运行时。调用层适配、业务鉴权、事务和 PostgreSQL 数据写回由 [backend](../backend/README.md) 负责。

本项目通过公网 MCP、relay 和本地 connector 调用受鉴权工具。部署步骤见[高代码部署与云地联动](../../docs/开发/AgentArts高代码部署与云地联动.md)，功能见[智能体功能需求](../../docs/方案/智能体功能需求.md)，对接见[B/C 交接说明](../../docs/协作/BC开发交接与MCP接入说明.md)。

R01 沿用既有视觉契约。食品分析使用模块独立契约，正式业务工具接线须按公共契约完成适配。跨角色字段、Schema、fixture 和工具包装见[跨业务通信契约 v0.2](../../docs/接口规范/跨业务通信契约_v0.2.md)。共享 `prepare_tool_call` 负责注入可信执行标识，规划与独立复核分别调用。

所有交付先推送任务分支并创建 PR，由非作者复验，仅 A 合并。协作规则见 [CONTRIBUTING](../../CONTRIBUTING.md)。
