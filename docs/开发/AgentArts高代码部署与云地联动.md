# AgentArts 高代码部署与云地联动

> 2026-10-29 API01—API08 已确认；逐工具字段、R/W 映射、版本与恢复细化以[跨业务通信 v0.2](../接口规范/跨业务通信契约_v0.2.md)为准。新增契约与路由预留不等于已启用或真实云地联调完成。

> 2026-11-06 更新。按设备事件、用户对话和夜间调度组织联调。A 负责主智能体与协作，B 负责①②，C 负责③④⑤。服务器存储、SDK／协议兼容组合、授权、租约及限额见[中转实施建议](../方案/智能冰箱技术路线与创新建议_待确认.md#relay-options)。

> 2026-11-24 更新。本文是**步骤与边界**；实际部署结果、云服务器现状、迁移数字与存储能力判定见[AgentArts 上云与云服务器部署记录](AgentArts上云与云服务器部署记录_20261121.md)。截至 2026-11-21：SWR 镜像已推送，AgentArts 运行时因账号工作空间未授权（`AgentArts.00000144`）未创建；腾讯云侧业务、relay、RAG 已运行但仅 HTTP。运行时装配代码在分支 `feat/a-agentarts-deploy-20261121`，未合入 `main`。

<a name="backend-boundary"></a>

## 1. 已确认路线与代码边界

Agent 代码使用 Python、LangChain／LangGraph 组织，由 A/B/C 在 `apps/agents` 交付，打包后部署到华为云 AgentArts 运行时。后端只提供业务、持久任务、确定性工具和外部能力接口；不在 backend 运行另一套 Agent、不写提示词编排、不加载 YOLO 或识图模型。

实际网页为 React／Vite SPA。网页和业务数据库仍以本地／手机部署为方向；中转服务器只承接 MCP、命令交付与结果核对。具体手机、Termux 环境、相机应用和视觉运行时未选定，8h 不是实测结论。

```mermaid
flowchart LR
    UI[局域网 React 页面] --> API[本地业务 FastAPI]
    API --> DB[(本地 PostgreSQL)]
    EDGE[相机与外部视觉程序] -.事件与关键帧.-> API
    JOB[后续独立业务 worker] -.外部能力接口.-> AG[AgentArts 高代码应用]
    AG -.MCP 工具请求.-> RELAY[公网 MCP 与持久中转]
    CON[后续本地 connector] -.主动 HTTPS 领取和回传.-> RELAY
    CON -.受控 T 服务.-> DB
```

虚线是待接入或待验证的链路，不代表已部署。浏览器不调用 MCP、不持有云凭据；Agent 不直连 PostgreSQL；模型提出的草稿仍需本地规则、版本守卫和必要用户确认。

## 2. 为什么高代码仍属于 AgentArts 平台部署

LangGraph 承担团队编写的状态图与编排，AgentArts 承担云端托管运行及其接口。两者位于同一条云端实现路线，不把核心编排移到本地 FastAPI。官方 SDK 支持 LangChain／LangGraph 等高代码框架。[华为 SDK 介绍](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_037.html)、[LangGraph 概览](https://docs.langchain.com/oss/python/langgraph/overview)

RAG 检索调用同样使用高代码实现。菜谱知识库采用自建 Milvus，当前由本机 Docker Standalone 持久化存储，后续由 A 迁移上云。DeepSeek 整理菜谱，百炼生成文档与查询向量；高代码图经受鉴权的检索 API 调用。启动、Pydantic 规范、agent2 预留客户端及迁移命令见 [RAG 开发目录](../../apps/RAG/README.md)。

平台运行时可通过 REST API 调用，请求和响应 JSON 由 Agent 代码定义。外部入口包括 `POST /runtimes/{runtime_name}/invocations`，容器 SDK 内部入口与外部网关地址要区分；不沿用低代码 `inputs` 封装、画布变量类型或 HTTP 节点 50s 限制作为高代码固定规则。[运行时调用概述](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_130.html)

本项目保留 WF_VISION、WF_MEAL、WF_HEALTH、WF_REVIEW_END、WF_NIGHT、WF_FALLBACK、MAS_FRIDGE 等逻辑名称，表示代码模块／图节点职责，不要求对应七个独立运行时，也不是官方预置资源名。

## 3. A/B/C 的平台部署步骤

| 步骤 | 要做的工作 | 可交付证据 |
| --- | --- | --- |
| 1. 核对账号 | 区域、IAM／委托、模型权限、SWR、运行时资源、出网和配额 | 实际可用清单；不以控制台试用代替正式调用验证 |
| 2. 组织源码 | A 开发主入口与协作，B 开发识图与食品分析，C 开发健康、饮食建议与夜间整合并维护独立复核。状态、模型与工具调用分层 | `apps/agents` 中可重建源码、依赖锁、输入输出及测试样例 |
| 3. 本地验证 | 在 Agent 工程验证 JSON 与分支、未知／失败、模型输出格式和工具错误 | fixture 与真实模型结果分开；后端不安装 Agent SDK 来代做 |
| 4. 运行时封装 | 以所选版本 AgentArts SDK 暴露调用入口与健康检查，确定端口、启动命令 | SDK 版本、容器入口、健康探针及完整终态格式 |
| 5. 构建镜像 | 使用与运行时匹配的架构，构建并推送 SWR 镜像 | 镜像 digest、依赖锁和代码提交；不只记录可变 latest |
| 6. 托管运行时 | 选择镜像、监听端口、入站鉴权、出网配置及日志 | runtime_name、endpoint、鉴权种类和实际版本；凭据不入库 |
| 7. 外部调用 | 分别验证 R01 图片、R02 文本、review 独立调用和 night 证据批的输入与终态 | 实际鉴权、脱敏请求／响应、Trace、耗时和失败样例 |
| 8. 工具联动 | 高代码应用作为出站 MCP 客户端连接中转，由 connector 执行本地工具 | 先验证 T01 授权只读，再接草稿、规则和复核。夜间按独立身份验证 T07 |
| 9. 产品验收 | 分别联调设备到页面、对话到用户确认、夜间批次到受限画像更新 | 三条链路各有可复跑证据，见第 6 节 |

原部署调研引用的 CLI 文档以 ARM64 构建环境为前提，镜像架构必须与目标运行时一致；这不要求手机承担 Docker 构建，也不说明现有中转服务器适合构建。[官方 CLI](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_039.html)、[控制台托管配置](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_031.html)

以上为后续实施步骤，本轮没有执行。发布、资源创建或服务器操作依实际授权进行，不因文档写了步骤就视为已完成。

## 4. 中转＋MCP＋本地业务如何实现

### 4.1 一次对话

1. W08 按用户会话受理请求，保存本地 job 与授权 context；浏览器取得 task_id。
2. 协调端登记本次云端运行的受限工具授权；worker 在数据库事务外调用 R02。
3. 云端图需要库存时发起 MCP 工具调用。服务器鉴权，持久保存命令与稳定 execution_id。
4. 本地 connector 主动领取命令，通过固定分派表执行 T 服务；不执行任意 URL／SQL／Shell。
5. 本地业务变更、执行回执与结果 outbox 同事务提交。网络发送在提交之后进行。
6. 服务器持久保存回传结果后 ACK，再返回 MCP 工具结果；云端继续规划／复核。
7. 终态回到本地 job，网页经 W09 与 W13 读取；W11 仍由用户凭据确认。

### 4.2 七个工具与桥接接口

| MCP 工具职责 | 原 T 能力 |
| --- | --- |
| 授权上下文 | T01 `/tools/context` |
| 保存／读取提案 | T02 `/tools/proposals`；T03 `/tools/proposals/get` |
| 确定性规则／独立复核记录 | T04 `/tools/proposals/validate`；T05 `/tools/reviews` |
| 有依据的营养计算 | T06 `/tools/nutrition-estimate` |
| 夜间推测提交 | T07 `/tools/profile-updates/commit` |

桥接采用已讨论的登记授权、领取、续租、结果、心跳、撤销、按 execution_id 核对七类操作。具体 B01—B07 字段、事务、lease token 重放和授权方式见待确认的中转实施建议。

手机仅需出站访问公网服务器，服务器不直接连接手机私网 IP。已有公网 IP 不解决手机那一段；主动领取协议承担这段通信。当前前端不必为此安装 MCP 客户端。

### 4.3 协议版本必须共同验证

MCP 2026-07-28 的 Streamable HTTP 已移除旧 GET stream 和协议级 session，仍可对一次请求返回 JSON 或请求范围 SSE。旧 2025-11-25 示例不能与新版消息／头部混用。[2026 传输规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)

中转 SDK v2／新协议是兼容验证候选，不能因为依赖文件存在就宣称实际 AgentArts 客户端支持。须记录客户端、SDK、协议的共同版本，再检验工具发现、鉴权、一次调用、JSON／SSE、失败、超时和断连；不依赖尚未验证的 Tasks 扩展实现长期离线恢复。

## 5. 全功能和硬件边界

- 采集、YOLO／运动／跟踪、方向和高清选帧在本地；未知移动候选不能因类别不匹配而丢失。
- 实时取流持续运行，跨帧归并同一非人体移动物体，选帧裁出一张物体独立图片。W04 原物体事件 → 本地 job → OBS 受限图片引用 → 一次初始 R01 识图 → 本地版本守卫。未识别时在前端保留待补充项，用户后续人工标注或手动补充拍摄并关联原事件。人工补充独立于采集流程，再次送模型由用户显式触发，人工修正优先于迟到结果。
- 库存、历史、画像和用户确认以现有 PostgreSQL 为准。AgentArts 记忆库可选用于对话记忆。
- 近期三小时候选和回收站 24h 由本地调度。夜间调度读取 PostgreSQL 增量业务记录，⑤生成带证据的偏好推测，经受限 T07 校验后写回 PostgreSQL。取出与实际食用分别记录，恢复候选只恢复关联。
- F01—F12、独立复核及一次修订规则不变；新增协议不自动补齐尚缺的事件、提案、回收和执行器。
- 断网、过期租约和 MCP 超时不能证明未执行。按 execution_id／operation_id 查回执，迟到结果只核对；不可换动作 ID 重做。
- 同机 >720p、采集 ≥12 FPS、YOLO 尽量实时及受控 8h 仍需真机联合负载测试，不引用平台连通替代性能结果。

<a name="integration-gates"></a>

## 6. 真实联调依赖

先按[交接说明](../协作/BC开发交接与MCP接入说明.md#handoff-by-role)复验共享契约与 fixture。A 用样例接主入口和协作状态，B/C 并行实现子图。接真实链路时按下面的依赖顺序留证。

| 链路 | 真实接线顺序 | 验收证据 |
| --- | --- | --- |
| [设备到页面](../方案/智能体功能需求.md#start-vision) | 实际 W04 受理与持久任务 → B 的 R01 → A 的本地版本守卫 → B 的食品分析及本地业务处理 → W13 通知及 W09／W07 重读 | 原事件、原帧及识图 Trace 可关联。未知、迟到结果、补录和页面断线均可复验。 |
| [饮食建议到用户确认](../方案/智能体功能需求.md#start-meal) | A 的 R02 主图、C 的 meal 子图及独立 review → 先接真实 T01 → 再接草稿、规则与复核工具 → W10／W11 | MCP、relay、connector 及本地 T 服务逐段留证。规划与复核的 invocation、版本及 hash 能与用户确认回执对应。 |
| [夜间整合](../方案/智能体功能需求.md#night-requirements) | A 的本地调度从 PostgreSQL 取增量记录 → C 的 night 输出偏好推测 → T07 校验后写回 PostgreSQL | 触发记录、batch_id、画像版本、证据引用、去重及显式限制保留。 |

真实工具联动依赖兼容协议、本地执行器、受限授权和回执恢复。已取得的 OpenAPI、契约与离线回归证据按日期查[开发与联调记录](开发与联调记录.md)。实际部署、页面联调和真机性能分别验收。

## 7. 阅读边界

- 查新增实现取舍：[中转实施建议](../方案/智能冰箱技术路线与创新建议_待确认.md#relay-options)。
- 查业务字段：[Web v0.1](../接口规范/接口规范_v0.1.md)和[跨业务 v0.2](../接口规范/跨业务通信契约_v0.2.md)。
