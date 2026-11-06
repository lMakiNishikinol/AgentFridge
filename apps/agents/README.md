# agents：AgentArts 智能体资产

保存团队部署到华为云 AgentArts 的 Python 高代码源码、LangChain／LangGraph 编排、提示词、工具包装与字段映射、知识处理说明、依赖锁、脱敏样例和发布证据。当前有本说明和 scripts/check_handoff.py 离线契约检查，尚无 Agent 图／模型编排源码或已发布资产；不能把平台 SDK 示例当作已完成接口。

2026-10-29 已确认高代码云端路线，具体部署与对接入口见[统一指南](../../docs/开发/AgentArts高代码部署与云地联动.md)；当前接口覆盖与缺口见[对接审查](../../docs/开发/开发与联调记录.md#coverage-review)。API01—API08 已确认；R01=视觉、R02=对话入口，review／night 独立。不要从旧错误目录映射开发。

| 负责人 | 资产范围 |
| --- | --- |
| B | ①图像识别、②食品分析 |
| C | ③健康画像、④饮食建议、⑤夜间整合，兼知识、独立复核与评测 |
| A | 主入口、多 Agent 协作与单体编排规划；另负责本地业务契约、连通性及 backend adapter |

实现时按 `vision`、`meal`、`entry`、`knowledge`、`health`、`night`、`review` 等职责组织源码和资产；这些子目录尚未创建。逻辑模块名不要求对应七个独立运行时。每次交付保留代码、依赖锁、输入输出、提示词／图节点与工具映射、镜像／运行时版本、真实／模拟状态和可复现证据，截图仅作辅助。

核心编排运行在 AgentArts，云端应用自身的调用入口属于本目录交付。业务 adapter、业务鉴权、事务及 MySQL 写入由 [backend](../backend/README.md) 实现，不在 backend 或手机另复制一套本地 Agent 服务。契约见 [接口规范](../../docs/接口规范/接口规范_v0.1.md)。

云端改动也要同步为分支中的记录并创建 PR；B/C 可以互审，**仅 A 可以合并分支／PR**。Git 合并与 AgentArts 发布分别留证，未发布、未联调不能写成已完成。完整规则见 [CONTRIBUTING](../../CONTRIBUTING.md)。

## A/B/C 开工与 MCP 声明

**本项目使用 AgentArts 高代码＋MCP＋公网 relay＋本地 connector，区别于云端直接请求手机 REST API；后端不实现 Agent。** 当前可独立进行契约和云端模块开发，真实工具链尚未启用。先核对[各角色功能需求](../../docs/方案/智能体功能需求.md#agent-roles)，再读[BC 开发交接与 MCP 接入说明](../../docs/协作/BC开发交接与MCP接入说明.md)，按文档安装共享包、分别运行 `--role B`／`--role C`；不需要安装 backend 或数据库。

## 已确认的接入契约

API01—API08 使用[跨业务通信 v0.2](../../docs/接口规范/跨业务通信契约_v0.2.md)、[逐工具 Schema](../../packages/bridge-contracts/schemas/business_v0.2.json)和[共享正反 fixture](../../packages/bridge-contracts/fixtures/business_v0.2.json)。云端包装器使用共享 prepare_tool_call 注入并持久恢复 execution/operation ID，只向模型暴露 model_input；R01/R02/night 分别校验，健康修改走用户 W11 确认。此处仍未新增 Agent 实现、LangGraph 图或云端发布资产。
