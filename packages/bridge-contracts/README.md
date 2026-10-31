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
