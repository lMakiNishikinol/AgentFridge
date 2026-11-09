# 共享业务与传输契约

本包只依赖 Pydantic，不包含 Agent、数据库、MCP SDK、云客户端或模型。后端与 relay 使用各自 uv.lock 引用本目录；B/C 云端工程可用本地路径安装同一包，再独立管理 AgentArts／LangGraph 依赖。

- [业务 v0.2 规范](../../docs/接口规范/跨业务通信契约_v0.2.md)：字段、单位、身份、状态、幂等、错误、期限与兼容。
- [机器目录](schemas/business_v0.2.json)：每个工具的 model_input／wire_input／wire_output，其他预留 DTO 和未注册 HTTP 映射。
- [共享正反样例](fixtures/business_v0.2.json)：A/B/C 共用，包含健康助手选择、七工具双向包、健康／夜间提案、非法包。

`fridge_bridge.business.prepare_tool_call` 接收业务参数及可信调用方已持久化的 execution_id／operation_id，不生成 ID，不执行工具。`ToolCheckpoint` 只能验证可序列化恢复记录，保存与原子性由云端调用方实现。模型仅暴露 BUSINESS_INPUTS；实际 MCP 包还需可信注入的 transport ID。失败后换新 ID 重做写操作不属于合法重试。

`contracts.py` 保留 bridge 0.1；`business.py`、`runtime.py`、`lifecycle.py` 为 business-0.2。显式 `migrate_proposal_ref` 仅用于旧数据迁移；在线 v0.2 拒绝 proposal_ref。新增 Web 路由、Agent、完整 connector 和真实云地联调尚未启用。

从 apps/backend 导出／检查：`uv run --locked python -m scripts.export_business_contracts [--check]`。业务契约快照与已实现 Web OpenAPI 独立，不可把 reserved 路由当作可调用端点。

B/C 首次接手请读[交接与 MCP 说明](../../docs/协作/BC开发交接与MCP接入说明.md)。纯视觉／设备 DTO 已在 `fridge_bridge.vision`／`fridge_bridge.edge`，无需导入 backend；后端旧模块兼容导出同一类型。`runtime.RUNTIME_INPUTS/OUTPUTS` 冻结 R01=VisionRequest/VisionObservation、R02=PlannerRequest/EntryResponse；review 和 night 独立，不新造 R03 活动路由。R02 终态包含既有 domain/stage 字段。

[运行时正反映射样例](fixtures/handoff_v0.2.json)配合 `apps/agents/scripts/check_handoff.py --role B|C|all` 检查。仅安装共享包和 Pydantic 即可；仓库内 fixture 与 Schema 不随普通 wheel 分发，开发复验需完整 checkout。发行包版本0.1.0、business-0.2和bridge0.1是不同版本轴，交接以 PR 最新提交及各自锁文件记录为准。

## 食品分析公共 DTO

`fridge_bridge.analysis` 交付 analysis-authority-v1、analysis-data-view-v1 的原样读取、analysis-data-view-v2 的分组完整记录，以及候选、发布请求和回执模型。

- `AnalysisAuthorityContext` 校验输入绑定、原始 provided_fields、字段证据和核验结果结构。
- `AnalysisCandidate.eligibility` 是 eligible／needs_input／ineligible 枚举。
- `AnalysisDataView.eligibility.status` 是视图有效状态。`AnalysisHandoff` 将候选放在 candidate，将视图放在 data_view，并校验两者的完整绑定一致。
- `AnalysisManifestV2` 校验 ref／record、逐条摘要、分组、来源依赖、严格版本身份和 references 的有序投影。
- `AnalysisPublicationRequest`、`AnalysisPublicationReceipt` 固定发布及回执字段，`validate_analysis_publication` 提供纯一致性守卫。

```python
from fridge_bridge.analysis import AnalysisAuthorityContext, AnalysisHandoff

authority = AnalysisAuthorityContext.model_validate(authority_payload)
handoff = AnalysisHandoff.model_validate(handoff_payload)
candidate_status = handoff.candidate.eligibility
view_status = handoff.data_view.eligibility.status
```

`capture_provided_fields` 必须用于补默认值之前的原始对象。`explicit_field_conflicts` 先检查不可变观察条目的作用域，再比较双方显式非空值。缺省 false 和 null 不产生显式矛盾。

`WireTimestamp` 保留原始时间字符串，manifest v1 保留原始对象，从而避免读取时因时区格式或补默认值改变历史摘要。新发布使用 v2。`manifest_payload` 返回可按既有 canonical／digest 规则核验的 JSON 对象。

[Schema 索引](schemas/analysis_v1.json) 的 models 项分别提供各模型的自包含 JSON Schema。[脱敏样例](fixtures/analysis_v1.json)包含 v1／v2、权威上下文、发布请求和回执。摘要、跨字段绑定等语义校验由 Python 模型执行，读取 Schema 不能替代这些校验。

`validate_analysis_publication` 的 authority、handoff 和当前指针版本由后端从持锁的权威记录构造。该函数只验证传入值的结构、摘要、关联和期限；数据的可信创建、观察条目范围、来源有效性、撤销与发布原子性仍由后端服务实现。整个内部上下文面向服务适配层，模型提示只使用经过筛选的业务字段。

②先核对这套 DTO 和样例，再交接消费适配。nutrition-core 算法、用例、本批包配置、策略实现注册、相关依赖和 T06 包装器由②分项提交，A 审查整合。新增权威服务、正式路由和数据库执行沿现有授权条件验收。

在安装共享包和 pytest 的 Python 3.12 环境中，从仓库根运行以下离线检查。

```text
python -m pytest packages/bridge-contracts/tests/test_analysis.py -q
```
