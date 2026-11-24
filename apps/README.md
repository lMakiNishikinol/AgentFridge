# apps：项目实现与资产

本目录采用用户 2026-10-25 整理的六个分区。当前各目录只有说明，尚无可运行应用；依赖版本、启动与测试命令随实际实现补齐。

| 目录 | 放什么 | 负责人 |
| --- | --- | --- |
| [agents](agents/README.md) | AgentArts 工作流、提示词、字段映射、脱敏样例和发布记录 | A 负责主入口、协作图及单体规划，B/C 交付子图 |
| [backend](backend/README.md) | FastAPI 业务服务、平台 adapter、worker／scheduler、设备与视觉采集代码 | A |
| [frontend](frontend/README.md) | React／Next.js 页面、API client、类型、SSE 与前端测试 | A |
| [rubbish](rubbish/README.md) | 在分支保存的废弃、试写、无意义或不进入正式交付的内容 | 产生内容的成员 |
| [sql](sql/README.md) | PostgreSQL 结构变更、初始化、脱敏种子数据与数据库脚本 | A |
| [relay](relay/README.md) | 独立 MCP 中转后端、持久队列与租约；独立数据库和迁移 | A |
| [RAG](RAG/README.md) | 自建 Milvus Standalone 与 `recipe_rag` CLI：菜谱采集、整理、向量化、两阶段检索与评估 | A |
| [store](store/README.md) | 项目资料、参考附件及脱敏小样本的来源索引 | 按资料归属维护 |

`agents` 沿既定 AgentArts 云端编排路线保存资产；业务 API 和运行时 adapter 属于 `backend`。`sql` 保存数据库相关源码，不保存运行中的数据库文件；`store` 保存资料，不替代 PostgreSQL 或 OBS。

所有测试版本、个人开发、实验、文档和 rubbish 内容都先提交并推送任务分支，再建 PR；**只有 A（项目负责人、仓库所有者）可以合并任何分支／PR**。rubbish 代码留在分支，通过 Draft PR 记录，不进入 main 的正式实现。规则详见 [CONTRIBUTING](../CONTRIBUTING.md)。

项目说明性文档统一放 [docs](../docs/README.md)，避免把方案复制到多个模块。各模块的正式测试跟随所属模块，不将有验收价值的测试代码视为垃圾。
