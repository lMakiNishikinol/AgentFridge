> 归档于 2026-10-29：保留当时原稿；旧路线、代码状态和参数不作为当前操作入口。归档不代表建议获批，请从[当前导航](../../../README.md)进入。

# AgentArts 高代码 WebUI 与 MCP 云地联动调研

> 调研日期：2026-10-28。本文区分官方能力、仓库现状与架构分析；新增选型见[LINK01—LINK03 建议](AgentArts高代码云地联动方案建议_待确认_20261028.md)，未将其并入固定需求。本轮只整理本地文档，未连接或配置服务器、部署应用、暂存、提交、推送或创建 PR。

## 1. 对两个问题的直接回答

**官方聊天页面与自己的聊天页面可以并存。** 页面只是入口；高代码运行时提供 API，团队可以用自己的 React 页面，通过 FastAPI 调用云端 Agent。官方调试或分享页面不会自动替换本地页面，也不会自动接管冰箱库存、设备和业务数据库。[华为高代码运行时调用概述](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_130.html)

**有开发者为 AgentArts 编写自己的 WebUI。** 本次找到并核对了一个 Python + LangGraph 高代码项目的页面和代理源码，见第 3 节。不能把低代码的网页发布说明，直接当作任意高代码应用也会获得同一套现成页面的保证。

**MCP 可以用于云端 Agent 调用本地业务，但准确的对象是“业务工具适配层”。** 前端仍提供页面，FastAPI 仍执行业务规则，MySQL 仍保存权威数据；MCP 将允许 Agent 使用的查询、提案和复核能力暴露为工具。MCP 本身不负责把局域网变成公网，也不替代视频采集、数据库事务、设备保活或可靠任务队列。[MCP 传输规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

**已有公网服务器能作为中转，但服务器的公网 IP 不等于手机的公网 IP。** 若工具逻辑留在局域网手机中，还必须有服务器到手机的可用通道，或者由手机主动取任务并回传结果。若工具直接部署在公网服务器，云端可直接访问服务器；工具要读手机的最新库存时，仍需解决第二段通信。

## 2. 用户条件与当前项目边界

本轮用户已明确：

- 按云端 AgentArts 高代码应用、Python + LangChain + **LangGraph** 的场景研究；已有本地前端和后端。
- 已有一台公网 IP 服务器，当前运行校区服务小程序后端；没有域名及备案，本轮只做测试 Demo，不计划购买域名。
- 看过 WebUI 分类后，已排除控制台预览、工作流试运行和 SDK 调试；此前看到的页面属于平台发布网页还是开发者自制页面，仍无法辨认。

此前已明确的约束继续有效：前端在局域网访问；设备方向为二手 Android／Termux，接受额外相机应用；前后端和 MySQL 同机；图像大于 720p、采集 ≥12 FPS，YOLO 尽量实时；受控连续测试 8h。云端 AgentArts 和已讨论的图片存储仍属于既有云端部分，不把中转服务器默认改成业务主机。

固定方案当前写的是 **AgentArts 低代码编排 + HTTP/API 工具，MCP 按需选择**。本文依照用户提出的高代码场景研究，不用旧方案否定该场景；也不把本次调研自动视为已经完成高代码迁移、重新安排 B/C 学习任务或完成云端部署。采用高代码后，需同步实际入口、适配器、团队交付和接口映射，功能及原每人每周 20h 容量不因此增加。

本轮检查的本地证据：

| 文件 | 可以确认的内容 | 不能据此推断的内容 |
| --- | --- | --- |
| [Agent 资产说明](../../../../apps/agents/README.md) | AgentArts 是编排中心，业务 adapter 在 backend | 当前目录已有可部署的 LangGraph 应用 |
| [聊天页面](../../../../apps/frontend/src/pages/chat/ChatPage/ChatPage.tsx)、[聊天 hooks](../../../../apps/frontend/src/features/chat/hooks/useChat.ts) | 页面和交互组织已存在，区分 preview 与 backend gateway | 已连通真实云端 Agent |
| [聊天 API](../../../../apps/frontend/src/features/chat/api/chatApi.ts) | 有 W08 请求封装；backendChatGateway 的 list/get/send/pin 当前仍抛 PendingContractError | 点击现有聊天页面已经完成真实对话、历史保存或工具调用 |
| [接口规范 v0.1](../../../接口规范/接口规范_v0.1.md) | W 为网页／设备业务 API，R 为后端调用 AgentArts，T01—T07 为业务工具 | 文档中全部端点已经实现；低代码请求体可原封不动用于高代码 |

## 3. WebUI 入口与可查看的演示

下表是辨认材料，不要求为查看演示先发布项目。官方链接中的截图可直接阅读；真正使用控制台或创建分享链接需对应账号和资源。本轮没有登录用户控制台或发布应用。

| 标识 | 类型与外观线索 | 演示／官方说明 | 与高代码的关系 |
| --- | --- | --- | --- |
| A | 控制台内“预览调试”，旁边有模型、技能等配置 | [单智能体调试，图 1](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0028.html) | 本页明确属于低代码开发，不证明高代码会自动生成相同产品页面；用户已排除 |
| B | 节点画布旁的试运行和输入输出面板 | [工作流试运行与截图](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0051.html) | 用于验证流程；用户已排除 |
| C | 通过“渠道管理 → 网页分享”发布，再“立即访问”的独立网页 | [网页发布说明，图 2／图 3](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0032.html) | 核实的是低代码单智能体网页渠道，不能泛化为高代码默认附赠 WebUI |
| D | agentarts dev 启动开发服务，invoke 或 HTTP 请求调试 | [官方 CLI 说明](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_039.html)、[SDK 开发调试文档](https://github.com/huaweicloud/agentarts-sdk-python/blob/main/docs/cn/toolkit_user_guide/dev.md) | 高代码调试能力；这两份资料没有证明 SDK 自带完整聊天网页；用户已排除 |
| E | 作者自定的登录页、工具侧栏、聊天框和业务布局 | [hw-agent-demo 项目](https://github.com/yanjundong/hw-agent-demo)、[页面源码](https://github.com/yanjundong/hw-agent-demo/blob/main/static/index.html) | 真实存在的 AgentArts 高代码自制 UI 示例；本轮核对源码，未完成其线上登录或对话 |
| F | 可连接 LangGraph 服务的通用聊天 UI | [LangChain Agent Chat UI 官方说明](https://docs.langchain.com/oss/python/langchain/ui)、[在线 UI](https://agentchat.vercel.app/) | 框架官方 UI，**并非华为官方 WebUI**；需要匹配服务协议 |

C 的官方文档描述了分享链接的有效期和调用额度；该入口适合快速展示，但不是本项目完整业务页面的替代物。具体当前租户能力和限制以账号实际页面为准。[网页发布说明](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0032.html)

E 的核对证据：仓库 README 声明使用 AgentArtsRuntimeApp、LangGraph 与 LangChain；`static/index.html` 的聊天逻辑向同源 `/invocations` 发送请求；`functions/invocations.js` 将请求代理到配置的 AgentArts Gateway。它证明“自己的 WebUI + 云端 AgentArts”有公开实现。该例的 Cloudflare、Microsoft 登录和模型选型只是作者实现，不是本项目新增要求。[运行时源码](https://github.com/yanjundong/hw-agent-demo/blob/main/app/webapp.py)、[代理源码](https://github.com/yanjundong/hw-agent-demo/blob/main/functions/invocations.js)

该例 README 提供了 [线上演示地址](https://hw-agent-demo.pages.dev/)，但本轮浏览工具未能打开，不能声称在线演示已验证。C 的链接由各应用发布生成，不能提供一个保证长期有效、无需账号的通用分享链接。当前证据足以列出 C/E 两类，但不足以识别用户此前看到的具体页面，不继续要求用户凭印象二选一。

## 4. 自己的前端如何接入高代码 AgentArts

可行调用关系为：`浏览器 → 本地 FastAPI → AgentArts 运行时 → 结果返回 FastAPI → 浏览器`。平台对外调用路径包括 `POST /runtimes/{runtime_name}/invocations`；容器内 SDK 的 `/invocations` 与外部平台路径需区分。请求 JSON 和返回结构由 Agent 代码定义，不能直接套用低代码的 `inputs` 包装，也不能假定兼容 OpenAI Chat Completions。[官方调用概述](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_130.html)

自己的页面负责冰箱库存、图片、补录、健康设置、菜谱确认和任务状态；云端负责已约定的推理与编排。业务后端持有云端调用凭据并校验结果。普通浏览器调用后端，不需要持有 AgentArts 管理密钥。

多个页面本身不会冲突，以下情况才会产生业务不一致：

- 两个页面分别保存历史，却以为它们共享同一会话。
- 官方分享入口与自制页面都能写同一家庭数据，却没有统一授权、幂等或版本检查。
- 页面自行把模型回复视为已入库／已确认，绕开业务后端。

业务 `thread_id`、LangGraph 的 checkpoint/thread 标识、AgentArts 运行时会话和 MCP transport session 分别服务不同层。相同显示名称不等于身份或记忆已经打通。官方会话头可以辅助 Agent 关联上下文，但业务历史、家庭权限和 LangGraph 持久化仍需由实现明确映射；不能因打开两个 UI 就声称共享记忆。

LangChain 的 Agent Chat UI 使用其服务端协议；把高代码应用托管到 AgentArts 后，外部入口不会自动变成完整 LangGraph Server。要复用该 UI，需核对 threads/runs/stream 等实际协议并适配。现有 React 页面继续对接 FastAPI 通常有更少的页面替换工作，这是结合本仓库的工程判断。[Agent Chat UI 文档](https://docs.langchain.com/oss/python/langchain/ui)

## 5. MCP 能包什么，不能替代什么

| 组件 | 在本项目中的职责 | MCP 的位置 |
| --- | --- | --- |
| React 前端 | 网页、用户确认、状态展示 | 一般不作为给 Agent 调用的工具本体 |
| FastAPI | 授权、规则、任务、工具、事务入口 | 可增加 MCP adapter，复用同一业务服务 |
| MySQL | 库存、事件、画像、提案、审计、任务事实 | 由后端受控读写，不必暴露通用 SQL 给模型 |
| 设备与视觉 | 摄像头、采集、YOLO／运动跟踪、选帧、事件上报 | 保持本地流程；必要设备状态可成为只读工具 |
| 云端 Agent | 识图、知识、菜谱、健康、复核与记忆推理 | 作为 MCP client 使用业务工具；也可直接调用 HTTP 工具 |

一套 MCP 服务可以包含多个工具，例如读取授权上下文、创建提案、读取提案、规则校验、记录复核、营养估算、夜间增量提交。工具定义可以映射现有 T01—T07，**这是一种可行适配方式，尚未实现或批准为必选项**。MCP 的收益是工具发现、参数 schema 和跨客户端复用；不会自动补齐业务语义、权限和幂等。

远程接入可使用 Streamable HTTP。旧 HTTP+SSE transport 与 Streamable HTTP 内可使用 SSE 是不同概念；不能简单写“SSE 全部淘汰”。stdio 是启动本地子进程的通信方式，在云端选择 stdio 不会让它直接执行手机上的程序。[MCP 规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

LangChain 支持把 MCP 工具接入 Agent，客户端版本需与团队锁定的依赖匹配；当前官方文档已列出新旧适配 API 的差异，不宜拼接不同版本教程。[LangChain MCP 文档](https://docs.langchain.com/oss/python/langchain/mcp)

还需区分两个方向：AgentArts **入站 MCP** 是把云端应用作为 MCP 服务供别人调用；本问题是云端 Agent **出站调用业务 MCP**。后者可由高代码中的客户端完成，也可研究平台 MCP Gateway；增加 Gateway 不会自动解决到手机的网络路由。[华为 MCP 运行时调用说明](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_067.html)、[官方 Gateway SDK 指南](https://github.com/huaweicloud/agentarts-sdk-python/blob/main/docs/cn/sdk_user_guide/gateway_user_guide.md)

## 6. 公网 IP、无域名与局域网手机的连接关系

### 6.1 哪一段已经具备条件

| 方向 | 当前条件下的判断 |
| --- | --- |
| 手机 → AgentArts | 原则上可主动发起 HTTPS；需手机能上网和有效运行时凭据 |
| AgentArts → 公网服务器 | 公网 IP 提供寻址条件；仍需服务监听、端口放行、出网配置和可接受的鉴权／证书 |
| 公网服务器 → 手机 192.168.x.x | 不能因为服务器有公网 IP 就直接访问；还需反向通道、VPN 路由，或手机主动领取请求 |
| 局域网浏览器 → 手机网页 | 走局域网地址，与是否对公网提供 MCP 是两件事 |

AgentArts 运行时需核对出网网络配置。连接某个云 VPC 不会自动接入家中或学校 Wi-Fi。[运行时托管与出网设置](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_031.html)

### 6.2 无域名不等于只能用明文 HTTP

HTTP／MCP 的地址在协议层可以采用 `IP:端口`，不强制要求购买域名。但平台连接器、证书、端口和 URL 校验是否接受实际地址，需在团队实际租户验证；本文没有做该验证。

截至本次调研，Let's Encrypt 已正式提供 **公网 IP 地址证书**，有效期为 160 小时。支持的 ACME 客户端可申请，不需要先购买域名。部署仍需证明对 IP 的控制权，并配置证书加载与续期；现有小程序服务使用的端口和反向代理必须先检查，不能直接占用或覆盖。[IP 证书正式可用公告](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability)、[Certbot 官方操作说明](https://letsencrypt.org/2026/03/11/shorter-certs-certbot)

华为低代码 MCP 的故障说明明确讨论了自签名证书不受信任的问题，也列出仅用于临时本地连通测试的 HTTP 方法。它不是对任意高代码网关、外网个人数据传输或所有平台入口都接受明文的保证。不能用“浏览器手动忽略告警”推断云端客户端也会信任证书。[华为 MCP 故障排除](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0323.html)

现行接口 v0.1 要求平台可达的固定 HTTPS 工具地址。本轮不会因“只做 Demo”自动把该要求改为公网 HTTP，也不讨论或推定以 IP 访问即可豁免任何服务商或属地要求。

### 6.3 可选网络架构及适用性

下表属于方案分析；具体优先级和采用建议在独立建议文档中。

| 路径 | 云端如何取得手机业务数据 | 与当前要求的关系 | 代价／限制 |
| --- | --- | --- | --- |
| P1：服务器反向转发 | 手机主动建立反向通道；云端请求服务器，再转给手机 HTTP／MCP | 手机继续持有完整服务；可保留现有 T 工具设计 | 需部署并验证反向客户端；服务端有公网 IP 仍不免除手机这一段 |
| P2：服务器工具网关 + 手机主动取请求 | HTTP／MCP endpoint 在服务器；手机通过出站轮询或长连接接收任务并回传 | 不要求手机开放公网入站；业务与 MySQL仍在手机 | 增加请求关联、租约、时限、幂等、断线与迟到结果处理；MCP 不自动提供这套桥 |
| P3：手机主动上传上下文，云端返回结构化结果 | 手机先读取授权库存／画像；调用云端，结果返回本地校验保存 | 不需要云端回拨手机，也可不使用中转；仍保留同机业务 | 需调整现有 R/T 调用顺序；云端期间无法随意读取最新手机数据，需版本检查和分阶段调用 |
| P4：业务 API／MySQL 迁到服务器 | 云端直接访问服务器工具；手机只上报设备事件 | 设备压力更低、网络关系更简单 | 改变“全部业务同机”的既有部署要求；不能默认采用，也不能把现有服务器空闲资源视为已核实 |

P1 可研究 frp 等反向连接工具；它解决连通，不替代应用鉴权。无域名可研究 TCP 通道及 IP 入口，不能照抄要求自定义域名的 HTTP 示例；Android／Termux 兼容性尚未实测。[frp 官方概述](https://gofrp.org/en/docs/overview/)

P2 在网络方向上不要求给手机做端口映射，但本质仍有应用层中转。如果 MCP 工具调用等待手机结果，整个等待必须短于实际 Agent／MCP／代理超时；手机离线时返回明确失败。若改为“先返回任务 ID、再取结果”，Agent 工具与编排也要适配，不能把该任务 ID 冒充已成功的库存查询。

P3 是工程备选，不是已经兼容 v0.1 的无改动替代。菜谱及健康提案可由云端生成后在本地保存；确定性校验后如需独立语义复核，再由本地发起复核调用，并把结果绑定到同一提案版本／内容。夜间任务同样可由本地发起。必须保留原修订次数、独立复核和用户确认边界，不能缩成功能只有聊天。

## 7. 对全部功能和硬件链路的覆盖检查

| 功能 | 必须保留的执行位置／事实 | HTTP 或 MCP 如何配合 |
| --- | --- | --- |
| 高清采集、YOLO／运动跟踪 | 手机持续采集；模型抽帧、跟踪与选择原图在本地；未知移动候选保留 | 不依赖每帧云请求；MCP 不承载连续视频 |
| 放入／取出识图、未知提醒、补拍 | 本地建立事件，按既有 W04 发送选定图片，R01 云端识别；不能把 LAN 图片路径传给云端当可访问 URL | 图片仍按 HTTPS／已确认 OBS 图片路线处理；补拍复用原事件，结果核对事件版本与终态 |
| 入库日期、新鲜程度、剩菜长期记录 | MySQL 保存批次、来源和库存流水 | 云端给出结构化识别或建议，业务后端决定有效写入 |
| 零食营养估算 | 缺份量／标签时保留 unknown；取出不等于食用 | T06 或本地预计算提供有依据结果，不让模型捏造精确数值 |
| 最近三小时、临时垃圾站 24h、恢复 | 数据库时间与调度任务；恢复候选不增加库存 | 不是 MCP session 或 LLM 记忆的过期策略 |
| 菜谱、“剩饭魔术师”、永久接受记录 | 上下文快照、提案、规则、独立复核、用户确认 | T01—T05 或经确认的分阶段等价流程；接受不重复扣库存 |
| 健康设置和夜间偏好汇总 | 明确修改由用户确认；夜间推测按授权 batch 和画像版本提交 | 区分 W11 与 T07，不让任意 MCP 工具绕过确认或覆盖明确限制 |
| 网页状态刷新与聊天 | 本地 API／任务结果为准，W13 SSE 只提示刷新 | 浏览器 SSE、Agent 输出流、MCP transport SSE 分别适配，不能当成同一条连接 |
| 断网与受控 8h 测试 | 设备采集和事件队列有界；网络恢复后幂等重试，记录实际结果 | 中转只改善连接路径，不保证手机保活、实时 FPS、离线识别或全天候可用 |

这些是对既有需求的适配核对，不是本轮已经完成的实现或验收。

## 8. 高代码联调前需要落定的边界

1. 运行时真实 endpoint、入站鉴权、请求／响应 schema 和实际流结束标记；不拿低代码节点 50 秒限制当成所有高代码请求统一限制。
2. 对外只暴露必要业务工具；家庭身份、context、调用作用域由可信服务绑定，不让模型随意指定家庭或执行任意 SQL／Shell。
3. W 写操作的 Idempotency-Key、T 写操作的 operation_id、提案／库存／画像／事件版本继续有效；网络超时后重试不等于可以再次扣库存。
4. 后端发起云端调用时，不持有等待回调才能释放的数据库锁或串行入口。按既有任务／worker 思路留出并发，使云端回调 T 工具时后端仍可响应。
5. 中转请求需有限时、离线状态和结果关联；迟到结果不能覆盖人工补录或已过期提案。断开 MCP 流也不等于服务端操作已经取消。
6. 已有服务器只确认“有公网 IP 且运行其他业务”；系统、余量、代理、开放端口、证书与当前服务隔离条件均未检查。本轮不改其配置。

后续路线取舍与最小验证步骤见[建议文档](AgentArts高代码云地联动方案建议_待确认_20261028.md)。固定功能和角色分工仍以[主方案](../../../方案/智能冰箱项目实施方案_六周.md)为准。
