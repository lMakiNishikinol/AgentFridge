# AOCI 试用索引

> 官方 AOCI-CODE 已接入。本文保留人工地图；正式认知通过仓库 AGENTS.md、aoci_rules 和实时 Guide 使用，状态以工具验证为准。见[使用说明](README.md)。

核对日期：2026-12-03。范围为项目规则、文档导航与写作规范、接口覆盖、主入口、夜间偏好提取、Termux 纯聚合、可选对话记忆，以及门口视觉和 W04 的分支审查。此文件是人工维护的认知地图。正式代码与数据库索引的状态以 AOCI 实时核验为准。路径以 AgentFridge 为基准。

## 阅读规则

先读工作区 AGENTS.md，再读本索引，最后核对任务涉及的源码、契约及测试。需求是目标，审查是带日期的证据，源码是静态实现证据，部署验收必须另有运行记录。发现矛盾时显式报告，不用摘要覆盖事实。条目采用 F（职责）、R（关系）、A（访问入口）、S（约束）的本地表达。

## 系统地图

2026-12-06 ⑤生产对接：[⑤ V2 内部生产接线契约](../接口规范/夜间偏好V2内部生产接线契约_20261206.md)冻结授权用餐证据、③④独立授权读取并要求与 T01 核对版本、内部暂停和归零差异、原操作回执。公开 v0.2 兼容。PR #85 为图内实现及离线证据，真实生产接线和 A/C 联验待完成。

2026-12-03 合并批次：PR #76（文档写作规范、`scripts/check_docs.py`、docs-check 工作流）、#75／#73／#70（B 的②→④剩菜门禁、食品类别与清单确认、食品分析三组离线联验）、#77（C 的视觉交接核查，含 A 补的取消帧空历史守卫）、#78（①②与③④节点策略调研、交接包专用分支规则）已依次合入 main。合并后实测：agents 相关 `97 passed, 1 xfailed`；`apps/backend/edge` 全绿（含取消帧 0.8／0.12 与阈值 0.5／0.7 回归）；`scripts/check_docs.py` 139 篇 0 错误。视觉校验的真实十段录像回放仍未执行，156／224 成绩属旧版本，不得沿用。正式 AOCI 索引尚未按本批维护（`code_missing` 15、`code_stale` 14），本页不能当作 aligned。PR #68 的交接包因已被 #64 取代、与现行契约（W11 确认即入历史、T02 保存）冲突且分支形态不合新规则，本轮未合入。

2026-12-03 C 交付复审：[PR #64](https://github.com/lMakiNishikinol/AgentFridge/pull/64)已交③多轮访谈/确定性总结、④复热/剩菜改造/联网扩展与新候选独立复核、⑤文本提取及聚合，运行算法统一在 `planning/`，`orchestration/preferences.py`仅兼容重导出。A 本轮复审修复默认画像版本0、否定清空及恢复证据/网页回执一致性，证据见[C交付复审](../审查/C交付复审_20261203.md)。新公共DTO、主图/worker、真实端口、实验区/撤销事务和AgentArts仍待接线，[下一轮联验包](../协作/智能体/交付/C_接线联验_20261203/README.md)列职责与场景；不得将图内完成等同真实业务验收。

2026-11-24 补充：PR #44 已以 79c0391 合入 main，包含夜间偏好聚合及部署装配代码。候选工作树曾有的 T07 本地事务和④排序适配须以实际 main 源码核对，不能因候选测试或 PR 合并推断它们已接线；真实授权、云地联调及业务写回仍须独立验收。

2026-11-24 再补充：PR #57（RAG → `apps/RAG`）、#53（agents 目录收敛：`orchestration/transport/`、`fridge_agents/night/`、`analysis/rag/js/`）、#51（C 的③④与独立复核，`src/fridge_agents/planning/`）已依次合入 main。合并后 main 实测：agents + nutrition-core `737 passed, 3 skipped`，`apps/RAG` `45 passed, 1 skipped`。这只是离线证据；真实模型、RAG、MCP/T04/T05/W11、数据库与 AgentArts 发布均未执行，`planning` 默认未装配在运行时，`--role` 入口仅重放固定样例。

| 对象 | F 职责 | R 关系 | A 入口 | S 约束与证据状态 |
| --- | --- | --- | --- | --- |
| 主智能体 | 对话路由、局部协作、补问恢复 | ③④、T01、共享运行时 DTO | apps/agents/src/fridge_agents/orchestration/main.py | 已抽查 MainInput 的任务和上下文校验；不能据此宣称 W08 或跨进程恢复已交付 |
| ①② | 云端识图与食品分析 | 边缘图片、分析数据、RAG | apps/agents/src/fridge_agents/vision/graph.py；analysis/graph.py | 文件存在；交付及接线状态查 docs/协作/食品分析/交付/B交付与复验索引_20261110.md |
| 门口视觉与 W04 | 跟踪取放动作，生成单图，受理后执行一次初始识图 | 边缘 outbox、设备 worker、B 子图、人工确认及库存 | apps/backend/edge/edge/pipeline.py、flow.py，apps/backend/app/devices/router.py、worker.py | GitHub main 已合并 W04 接线（PR #46）。PR #47 并行复审修复证据串线和容器误报，十段原视频重跑验得 156/224、0 重复、0 未匹配上报。真实 W04、PostgreSQL、百炼和营养 RAG 有上轮固定单家庭、单冰箱整批证据。本轮另做 5 张历史裁图的独立真实百炼复测；设计边界、已知问题与未验证项见 docs/方案/专题/边缘视觉方案.md |
| 上云部署 | 云服务器编排、AgentArts 镜像与运行时、存储能力判定 | SWR、云服务器、PostgreSQL、Milvus Lite、relay | docs/开发/AgentArts上云与云服务器部署记录_20261121.md | 2026-11-21 四容器上线、镜像已推送、运行时因账号工作空间未授权未创建；历史环境仅 HTTP，云地未联调；compose 编排与运行时装配分别已合入 main，但生产构建入口仍有验收门禁 |
| ④并发规划 | 上下文与检索汇合、方案与复核 | T01、Milvus、T04、T05、W11 | docs/方案/专题/主编排程序开发方案.md | 需求：参数独立才并行，依赖时串行；同家庭、任务、输入版本；独立复核不能由规划身份替代 |
| ③⑤ | 画像确认、夜间偏好提取 | PostgreSQL 增量、night、T07、Termux 纯聚合 | docs/方案/智能体功能需求.md；apps/agents/src/fridge_agents/orchestration/preferences.py；apps/agents/deploy/termux/night_local/core.py | 偏好聚合及 Termux 纯聚合已随 PR #44 合入 main；合成样例的一致性测试不代表手机实测。真实证据 provider、模型调用、本地调度与 T07 写回仍须核验，③状态另行核对 |
| 业务 API | 确定性规则、权限和事务 | 页面、数据库、业务工具 | apps/backend/app/main.py → app.application.create_app | 已抽查应用入口；正式画像与业务事实以 PostgreSQL 为准 |
| 对话辅助记忆 | 可选对话记忆，供后续评估接入 | chat worker、AgentArts Memory Space | docs/方案/智能体功能需求.md | 当前 main 不含曾在其他工作区验证的 AgentArts Memory 适配器；历史离线结果不证明当前后端已接线或已连接云端，记忆不替代 PostgreSQL 正式画像 |
| 页面 | 用户交互与业务 API 接线 | FastAPI、任务及提案状态 | apps/frontend/src/app/router/router.tsx | 入口存在；页面占位与正式接线需分别核实 |
| 公网中转 | 工具发现及调用中转 | 云端 Agent、本地 connector | apps/relay/relay_app/main.py；docs/开发/AgentArts高代码部署与云地联动.md | 不把 DTO、预留绑定或中转存在视为云地全链路验收 |
| 菜谱 RAG | 数据采集、整理、向量检索 | DeepSeek、百炼、Milvus、④ | apps/RAG/README.md；apps/RAG/recipe_rag/models.py | 与开发用认知索引分开；AOCI 不进入菜谱检索结果，不替代 Milvus。RAG 已随 PR #57 迁入 `apps/RAG`（原仓库根 `RAG/`，2026-11-24）；检索卡及两阶段重排经 PR #50 合入 main。运行部署、本机数据与配置迁移须按 apps/RAG/README.md 在维护窗口另行验收 |
| 数据库 | 业务与中转持久化 | ORM、迁移、事务 | apps/backend/app/db/models.py；apps/backend/docs/PostgreSQL迁移与本地启动_20261109.md | 2026-11-21 曾只读核对本机业务库与 relay 库的 34 张表并建立表级认知；此历史快照不证明当前数据库与迁移一致 |
| 接口及流程审查 | 记录已注册、预留和缺口 | W/T/R 契约、架构图、实现 | docs/审查/接口与流程图覆盖审查.md | 审查记录 W08/W10/W11 未注册；修改相关行为前重新查当前路由，不能仅引用历史结论 |

2026-12-06 分支证据见 [⑤夜间偏好 V2 接线与验收](../开发/夜间偏好V2接线与验收_20261206.md)。A 侧分支新增真实用餐记录、独立授权读取及 T07 原操作对账。本地专用 PostgreSQL 已复跑十例，共享环境验收和正式 AOCI 更新待补证。

## 跨模块不可破坏条件

- 视觉：同一移动物体跨帧归并、一张独立图、一次初始识图；未知事件走人工标注或关联补拍。
- worker：逐轮请求幂等、当前等待回合、租约代次、已登记 R02 与 checkpoint 恢复；未知写入按原操作标识对账。这些是目标约束，不是已交付声明。
- W11：用户明确选择，T04 和独立 T05 同时通过，同提案版本及哈希，事务内保存一份所选快照。
- 偏好：有效自然日按制作、食用和有效评价计算；接受为弱证据，纠正或删除需重算；不足七日降低历史权重。
- 默认成年人模式统一数值目标留空；无法可靠换算的营养保持未知。

## 维护与验收

修改条目对应文件后，重新阅读源码及相关契约，更新职责、依赖、状态和证据日期。新增模块必须补入口；删除文件必须清理条目。业务变更先完成适当验证，再更新索引。不得只凭目录名推断实现，不记录凭据或业务行数据。

本文仅作人工地图，不声称当前官方 verify/check 通过；正式资产以仓库根目录及实时 Guide 为准，不能把本文件改名成官方 aoci.code.txt 冒充受治理索引。


### 2026-12-11 前端联调与管理接口

新增聊天文件夹、归档/回收站恢复、库存手动移除和独立模型 API 连接。证据为 `apps/backend/app/chat`、`inventory`、`model_settings`、迁移 `20261211_pg_0009` 与前端对应 feature。智能体和 RAG 新增服务身份读取模型连接；当前为源码及本地验证，不代表已部署。接口矩阵、剩余入口和部署顺序见[联调交接](../../apps/frontend/docs/接口对齐审查与联调交接_20261211.md)。
