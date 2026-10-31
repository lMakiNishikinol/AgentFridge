# AgentArts 高代码部署与云地联动

> 2026-10-29 API01—API08 已确认；逐工具字段、R/W 映射、版本与恢复细化以[跨业务通信 v0.2](../接口规范/跨业务通信契约_v0.2.md)为准。新增契约与路由预留不等于已启用或真实云地联调完成。

> 更新：2026-10-29。用户本次明确将技术路线改为 AgentArts 高代码云端部署。本文是当前路线与官方部署依据的统一入口；服务器存储、SDK／协议兼容组合、鉴权 profile、租约和限额的新增选择仍见[RE01 待确认](../方案/后端中转服务器与MCP实现细化_建议待确认_20261028.md)。只更新本地文档，未执行安装、部署或模型调用。

## 1. 已确认路线与代码边界

Agent 代码使用 Python、LangChain／LangGraph 组织，由 B/C 在 `apps/agents` 交付，打包后部署到华为云 AgentArts 运行时。后端只提供业务、持久任务、确定性工具和外部能力接口；不在 backend 运行另一套 Agent、不写提示词编排、不加载 YOLO 或识图模型。

实际网页为 React／Vite SPA。网页和业务数据库仍以本地／手机部署为方向；中转服务器只承接 MCP、命令交付与结果核对。具体手机、Termux 环境、相机应用和视觉运行时未选定，8h 不是实测结论。

```mermaid
flowchart LR
    UI[局域网 React 页面] --> API[本地业务 FastAPI]
    API --> DB[(本地 MySQL)]
    EDGE[相机与外部视觉程序] -.事件与关键帧.-> API
    JOB[后续独立业务 worker] -.外部能力接口.-> AG[AgentArts 高代码应用]
    AG -.MCP 工具请求.-> RELAY[公网 MCP 与持久中转]
    CON[后续本地 connector] -.主动 HTTPS 领取和回传.-> RELAY
    CON -.受控 T 服务.-> DB
```

虚线是待接入或待验证的链路，不代表已部署。浏览器不调用 MCP、不持有云凭据；Agent 不直连 MySQL；模型提出的草稿仍需本地规则、版本守卫和必要用户确认。

## 2. 为什么高代码仍属于 AgentArts 平台部署

LangGraph 承担团队编写的状态图与编排，AgentArts 承担云端托管运行及其接口。两者位于同一条云端实现路线，不把核心编排移到本地 FastAPI。官方 SDK 支持 LangChain／LangGraph 等高代码框架。[华为 SDK 介绍](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_037.html)、[LangGraph 概览](https://docs.langchain.com/oss/python/langgraph/overview)

平台运行时可通过 REST API 调用，请求和响应 JSON 由 Agent 代码定义。外部入口包括 `POST /runtimes/{runtime_name}/invocations`，容器 SDK 内部入口与外部网关地址要区分；不沿用低代码 `inputs` 封装、画布变量类型或 HTTP 节点 50s 限制作为高代码固定规则。[运行时调用概述](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_130.html)

本项目保留 WF_VISION、WF_MEAL、WF_HEALTH、WF_REVIEW_END、WF_NIGHT、WF_FALLBACK、MAS_FRIDGE 等逻辑名称，表示代码模块／图节点职责，不要求对应七个独立运行时，也不是官方预置资源名。

## 3. B/C 的平台部署步骤

| 步骤 | 要做的工作 | 可交付证据 |
| --- | --- | --- |
| 1. 核对账号 | 区域、IAM／委托、模型权限、SWR、运行时资源、出网和配额 | 实际可用清单；不以控制台试用代替正式调用验证 |
| 2. 组织源码 | B 负责识图／菜谱／入口；C 负责检索／健康／复核／夜间；状态、模型调用和工具调用分层 | `apps/agents` 中可重建源码、依赖锁、输入输出及测试样例 |
| 3. 本地验证 | 在 Agent 工程验证 JSON 与分支、未知／失败、模型输出格式和工具错误 | fixture 与真实模型结果分开；后端不安装 Agent SDK 来代做 |
| 4. 运行时封装 | 以所选版本 AgentArts SDK 暴露调用入口与健康检查，确定端口、启动命令 | SDK 版本、容器入口、健康探针及完整终态格式 |
| 5. 构建镜像 | 使用与运行时匹配的架构，构建并推送 SWR 镜像 | 镜像 digest、依赖锁和代码提交；不只记录可变 latest |
| 6. 托管运行时 | 选择镜像、监听端口、入站鉴权、出网配置及日志 | runtime_name、endpoint、鉴权种类和实际版本；凭据不入库 |
| 7. 外部调用 | 从服务端实际调用文本和图片输入，解析终态和失败 | 脱敏原请求／响应、Trace、耗时和费用；HTTP 200 不直接当业务成功 |
| 8. 工具联动 | 高代码应用作为出站 MCP 客户端连接中转，由 connector 执行本地工具 | AgentArts → MCP → 本地 T01／T02，随后逐项其余工具证据 |
| 9. 产品验收 | 局域网页面经业务 API 发起任务、读取结果、补录和确认 | 真实事件—库存—提案—独立复核—用户确认闭环 |

官方当前 CLI 文档以 ARM64 构建环境为前提，镜像架构必须与目标运行时一致；这不要求手机承担 Docker 构建，也不说明现有中转服务器适合构建。[官方 CLI](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_039.html)、[控制台托管配置](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_031.html)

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

桥接采用已讨论的登记授权、领取、续租、结果、心跳、撤销、按 execution_id 核对七类操作。具体 B01—B07 字段、事务、lease token 重放和授权方式以 RE01 的待确认实现细节为准，不在此复制另一套契约。

手机仅需出站访问公网服务器，服务器不直接连接手机私网 IP。已有公网 IP 不解决手机那一段；主动领取协议承担这段通信。当前前端不必为此安装 MCP 客户端。

### 4.3 协议版本必须共同验证

MCP 2026-07-28 的 Streamable HTTP 已移除旧 GET stream 和协议级 session，仍可对一次请求返回 JSON 或请求范围 SSE。旧 2025-11-25 示例不能与新版消息／头部混用。[2026 传输规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)

RE01 的 SDK v2／新协议是兼容验证候选，不能因为依赖文件存在就宣称实际 AgentArts 客户端支持。须记录客户端、SDK、协议的共同版本，再检验工具发现、鉴权、一次调用、JSON／SSE、失败、超时和断连；不依赖尚未验证的 Tasks 扩展实现长期离线恢复。

## 5. 全功能和硬件边界

- 采集、YOLO／运动／跟踪、方向和高清选帧在本地；未知移动候选不能因类别不匹配而丢失。
- W04 原事件／图片 → 本地 job → OBS 受限图片引用 → R01 高代码视觉 → 本地版本守卫。视频不经 MCP；补拍复用原事件，人工补录优先于旧结果。
- 库存、历史、画像和用户确认以本地 MySQL 为准；服务器中转状态不是第二份业务权威。
- 近期三小时候选、回收站 24h 和夜间增量由本地调度。夜间云端推理经受限 T07 提交；取出不等于食用，恢复候选不增加库存。
- F01—F12、独立复核及一次修订规则不变；新增协议不自动补齐尚缺的事件、提案、回收和执行器。
- 断网、过期租约和 MCP 超时不能证明未执行。按 execution_id／operation_id 查回执，迟到结果只核对；不可换动作 ID 重做。
- 同机 >720p、采集 ≥12 FPS、YOLO 尽量实时及受控 8h 仍需真机联合负载测试，不引用平台连通替代性能结果。

## 6. 当前现状与下一步顺序

2026-10-30 交接更新：API01—API08 已形成共享模型、七工具 Schema 和 fixture。视觉／设备 DTO 可独立安装使用，R01=视觉、R02=对话入口，review／night 为单独调用。B/C 可按[交接与 MCP 说明](../协作/BC开发交接与MCP接入说明.md)开始离线开发；共享包干净安装可复验，真实 AgentArts／公网 relay／connector 尚未打通。以下2026-10-29记录保留为当时事实，最新验证见[BC 交付前检查](BC交付前检查_20261030.md)。

2026-10-29 只读核对：业务 OpenAPI 为 24 路径／26 操作；存在视觉 DTO／Protocol 与禁用端口；另发现 `apps/relay` 的依赖草稿和 `packages/bridge-contracts` 契约源码。这些文件不证明 relay／connector 已启动、MCP 兼容已通过或云端已部署。本轮不安装依赖、不执行服务或模型。

后续顺序：协议兼容试验与业务契约核对 → 本地事件／提案／T 服务 → 隔离中转与迁移 → connector／回执／outbox → 云端真实接线 → 全功能与 8h 验收。原 A/B/C 职责和六周 360h 不变；不得把历史桥接 32—56h 粗估叠加为免费容量，路线切换的学习／构建成本需在原时段统筹并如实记录。

## 7. 阅读边界

- 查已确认架构和后端现状：[后端实施基线](../方案/后端实现方案_已确认边界与实施基线_20261028.md)。
- 查新增实现取舍：[RE01](../方案/后端中转服务器与MCP实现细化_建议待确认_20261028.md)。
- 查业务字段：[接口 v0.1](../接口规范/接口规范_v0.1.md)、[页面接口增量](../接口规范/前端页面接口增量_20261028.md)、[视觉预留](../接口规范/YOLO与识图模型接口预留_20261028.md)。
- 查旧比较和来源：[归档索引](../归档/2026-10-29/README.md)。旧低代码操作和旧代码现状不再作为开工说明。
