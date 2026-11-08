# agents：智能体源码与 AgentArts 资产

> 家庭剩菜扩展：新增整道熟菜识别、调用方剩菜确认及基于保存历史的条件化建议，见 [剩菜识别与保存](docs/剩菜识别与保存.md)。真实熟菜识图准确率尚未验证。

> **2026-11-08 本地实现更新**：按 B 最新分工，已新增食品识别和食品分析两个独立 LangChain / LangGraph 子图，源码在 `src/fridge_agents/`。安装、运行、文件说明和能力边界见[两个子智能体开发说明](docs/两个子智能体开发说明.md)，验证见[本次验证记录](docs/子智能体验证记录_20261108.md)。本次没有实现主智能体调度，也未部署 AgentArts。下文人员表为历史平台规划，B 本次工作范围以上述两个子智能体为准。

> **文档 RAG 已接入②**：使用 `qwen3.7-text-embedding-flash`（1024 维）检索条件匹配的资料，由 `qwen3.8-flash` 选择有来源的完整段落。通过 `--rag-index` 显式启用，见 [RAG 接入与使用](docs/RAG接入与使用.md)。营养计算与日期规则继续由结构化数据处理。

保存团队部署到华为云 AgentArts 的 Python 高代码源码、LangChain／LangGraph 编排、提示词、工具包装与字段映射、知识处理说明、依赖锁、脱敏样例和发布证据。当前已有 src/fridge_agents/ 两个独立子图与离线契约检查；尚未部署 AgentArts，真实保存规则及完整食品资料仍待扩充。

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

本次新增识图图沿用 R01；食品分析图使用独立模块契约与可选文档 RAG，尚未接入正式业务工具。
