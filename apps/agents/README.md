# agents：AgentArts 智能体资产

保存团队在华为云 AgentArts 构建的工作流、提示词、节点映射、知识处理说明、脱敏样例和发布证据。当前仅有本说明，不表示平台资产已完成或已发布。

| 负责人 | 资产范围 |
| --- | --- |
| B | 识图、菜谱、入口、一次修订及平台发布 |
| C | 知识、健康、夜间记忆、独立复核、重验及评测 |
| A | 业务工具契约、连通性及 backend 内的运行时 adapter |

实现时按 `vision`、`meal`、`entry`、`knowledge`、`health`、`night`、`review` 等职责组织资产；这些子目录尚未创建。每次交付保留输入输出、提示词、字段引用、版本、真实／模拟状态和可复现证据；平台不能导出时提供节点表，截图仅作辅助。

核心编排继续在 AgentArts。FastAPI adapter、鉴权、事务及 MySQL 写入由 [backend](../backend/README.md) 实现，不在此复制一套独立 Agent Web 服务。契约见 [接口规范](../../docs/接口规范/接口规范_v0.1.md)。

云端改动也要同步为分支中的记录并创建 PR；B/C 可以互审，**仅 A 可以合并分支／PR**。Git 合并与 AgentArts 发布分别留证，未发布、未联调不能写成已完成。完整规则见 [CONTRIBUTING](../../CONTRIBUTING.md)。
