> 归档于 2026-10-29：保留当时原稿；旧路线、代码状态和参数不作为当前操作入口。归档不代表建议获批，请从[当前导航](../../../README.md)进入。

# AgentArts 开发、部署方式与本项目服务边界

> 核查日期：2026-10-25（北京时间）。依据华为云官方公开文档；未登录团队 AgentArts 账号、创建云资源或实测调用。本文回答平台能力及既有路线，不将其他开发方式改为本项目新增要求。

## 1. 结论

**AgentArts 既支持云端可视化低代码开发，也支持本地高代码开发后部署到云端运行。开发位置和最终运行位置是两个问题。**

| 方式 | 开发在哪里做 | 运行与调用 | 对本项目的关系 |
| --- | --- | --- | --- |
| 低代码工作流、单智能体、多智能体 | 华为云控制台配置节点、提示词、模型、工具和知识 | 调试后发布，业务系统通过平台 API 调用 | 已确认路线；B/C 按既有学习计划实施 |
| 高代码开发与运行时托管 | 本地 IDE、Python 及适配框架编写、调试代码 | 将 Agent 制成镜像部署到 AgentArts 运行时，再对外调用 | 平台支持，但本项目尚未选择切换 |
| Managed Agents | 在平台提供配置 | 由平台管理构建和运行 | 也是官方创建方式，不能自动等同于本项目已选的低代码工作流 |

官方[选择开发路径](https://support.huaweicloud.com/qs-agentarts/agentarts_04_0002.html)分别介绍 Managed Agents、托管运行时及低代码编排；[低代码开发流程](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0001.html)明确工作流及多智能体发布后的 API 调用方式。不能把平台全部能力概括成“只能云上拖节点”，也不能因为它有 SDK 就认定本项目需要本地编写一套 Agent 框架。

高代码官方说明是“本地开发 → 标准化接入 → 云端托管”的链路；[运行时 SDK CLI](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_039.html)还提供本地开发调试入口。这表示可以本地调试 Agent，不表示所有云端托管、记忆和工具能力都已完整离线化。[托管与运行概述](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_001.html)

## 2. 当前项目中的三个部分

```mermaid
flowchart LR
    FE[前端 Next.js / React] -->|用户 API、上传、确认| API[业务后端 FastAPI]
    API --> DB[(MySQL)]
    API --> OBS[OBS 图片]
    API -->|adapter 调用已发布运行时| AA[AgentArts 云端应用]
    AA -->|HTTP 工具：读取、提案、校验、复核| API
    AA --> MODEL[已配置的云端模型与知识]
    EDGE[边缘检测与选帧] -->|设备事件| API
```

- **业务后端**：由 A 实现和部署。管理身份、库存、批次、用户确认、任务、营养计算、数据版本和业务事实。
- **Agent 服务侧**：在当前路线中，是 B/C 构建并发布的 AgentArts 云端应用，包括 WF_VISION、WF_MEAL、WF_HEALTH、WF_NIGHT、WF_REVIEW_END 和 MAS_FRIDGE。不是必须另建的一个本地 Python Web 服务。
- **调用适配模块 adapter**：属于 A 的业务后端。统一平台地址、鉴权、session、输入映射、流式响应解析、错误转换及结果结构校验；不重复实现 B/C 的核心编排。

因此，用户所问的“业务后端与服务后端通信”，本轮契约按 **FastAPI → AgentArts 调用**及 **AgentArts → FastAPI 工具调用**两条方向说明。若以后明确选择独立高代码 Agent 服务，再单列提案和契约，不在本轮默认增加第二套后端。

## 3. 对接口设计最重要的四个事实

1. **两个方向都要可达。** 本地 FastAPI 能访问华为云，不代表云端 HTTP 节点能访问本地 FastAPI。云端看到的 localhost 是云端环境。真实工具联调必须有平台可达的固定 HTTPS 工具地址、鉴权和网络路径；未准备时只能标记 mock，不能声称双向联通。HTTP 节点固定域名、GET/POST 和响应限制见[官方 HTTP 节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)。
2. **平台调用与工具调用不是同一种协议封装。** 调用工作流／智能体使用平台运行时接口、相应头和 inputs；工具响应才使用项目的 ok/request_id/data/error。平台返回不能直接当成项目业务 JSON。[官方运行时调用](https://support.huaweicloud.com/api-agentarts/InvokeRuntime.html)
3. **外部调用可能返回流式事件。** adapter 应识别实际 Content-Type，按当前运行时事件格式读取最终结果、记录失败及 Trace；浏览器收到的是业务任务状态。AgentArts 的返回流、HTTP 工具节点和浏览器 SSE 是三条不同连接，限制不能相互套用。最终事件名称和嵌套路径需用发布版实际响应核对，不能伪造。
4. **AgentArts 托管 Agent，不自动完成业务部署。** 平台运行 Agent 不等于替团队部署 Next.js、MySQL、FastAPI 或设备程序；模型有记忆能力也不代替业务库存账本。持久事实和幂等继续由已确认的业务层负责。

## 4. 对比赛路线的判断

保持已确认的低代码编排及发布路线：核心 Agent 的构建、编排、工具、知识与运行证据在 AgentArts 中真实体现。业务后端直调一个云模型，并不能证明已经完成了 AgentArts 平台应用。

本次平台调研不能替代官方赛题对所有高代码路线的资格解释；没有根据这些技术文档自行宣称“任意本地框架套一层托管就必然满足第二赛题”。若要切换开发范式，需另外核对当前赛事材料与账号能力。

## 5. 开工前的实测确认清单

| 确认项 | 负责人 | 当前状态 |
| --- | --- | --- |
| 同一工作空间与区域、可调用模型、所需计费或调用权限 | B 主核、C 复核 | 待账号验证 |
| WF_VISION 与最小查询工作流的 endpoint/runtime_name、发布版本 | B | 待实际发布 |
| 发布版请求头、图片输入与最终响应结构 | A/B | 待真实样例 |
| 固定 HTTPS 工具域名、API Key、云到业务层网络可达性 | A，B/C 配置 | 待环境验证 |
| 库存、提案与复核字段映射 | A/B/C | 按 v0.1 契约联调后冻结 |

后续实施入口：[一周日程](../../../开发/业务端MVP_一周日程.md)、[接口规范](../../../接口规范/接口规范_v0.1.md)、[协作规范](../../../../CONTRIBUTING.md)。
