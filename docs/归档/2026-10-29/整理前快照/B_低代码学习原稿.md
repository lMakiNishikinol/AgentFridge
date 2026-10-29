> 归档于 2026-10-29：保留当时原稿；旧路线、代码状态和参数不作为当前操作入口。归档不代表建议获批，请从[当前导航](../../../README.md)进入。

# 成员 B：AgentArts 详细学习路线与三天任务

> 更新：2026-10-23（北京时间）。已确认方案的执行细化，非新增建议；N01—N05 已并入主方案第 7.4 节。
> 主责：识图、菜谱、入口与发布。前三周 MVP，后三周完善与比赛交付；每三天一个节点，共 14 个节点。

2026-10-25 接口交接入口：[v0.1 契约](../../../接口规范/接口规范_v0.1.md)、[AgentArts 运行边界调研](../调研/AgentArts开发与部署方式_20261025.md)。READ_PROPOSAL 的只读路由补齐为 `/tools/proposals/get`；字段在真实联调后冻结，原阶段工时不另加。

## 1. 如何使用本文件

先按 S1—S7 做出真实 MVP，不先学完一套完整课程。每个节点先读指定官方资料，再操作、交付、验收。S8—S14 细化主方案既有后三周任务，不另加产品方向。细节或契约冲突时以[固定主方案](../../../方案/智能冰箱项目实施方案_六周.md)第 7.4、9—14 节为准，及时同步文档。

日期暂按 **2026-10-24 开始、11-13 完成 MVP、12-04 完成六周**，是计划假设，实际开工日改变可整体平移；赛事正式作品截止需另按通知核查。每人前三周 60h、后三周 60h，六周 120h。下文操作说明包含在任务工时内，不另算学习、文档、会议或联调工时。

A 负责前后端、MySQL、视觉与硬件、事务、调度和部署；B/C 独立交付真实 AgentArts 资产。少量适配草稿已获准，但须由 A 审查合入，不把生产后端责任转给队友。常见食品开放识别；15—20 类食品、5—10 种零食是首批验证样本，不是识别上限。

## 2. 开始前必须掌握的概念和操作

| 概念 | 你必须能做的事 |
| --- | --- |
| String、Number、Boolean、数组与对象 | 看懂一份 JSON；明确 null、空数组、0 和失败的区别 |
| 开始／模型／结束节点 | 定义输入，用变量选择器引用，在提示词用模型输入变量，显式映射输出 |
| HTTP/API 工具 | 区分请求体与响应体；实际调用 A 的工具，不凭模型记忆回答库存 |
| 知识检索 | 资料先入库，实际检索片段进入模型输入；知识不能替代当前库存和目标 |
| 工作流发布 | 独立预览、发布版本、外部调用分别验证，保留 Trace 与版本 |
| 提案与确认 | 模型只给候选，A 校验并保存；用户确认后才执行对应业务更新 |
| 夜间记忆 | 云端低成本模型总结证据，不训练模型，画像可追溯和纠正 |

**共用请求字段。** request_id、context_id、query 是常用输入；设备识图另有 event_id、direction、image。result_ref 是后端草稿引用；domain/stage/review_status 表达业务阶段。多智能体状态使用标量，复杂内容从授权工具读取。同名同类型输出按实际界面映射，不把整个 MySQL 记录直接塞进全局变量。

**先做这个练习。** 新建开始 → 模型 → 结束：开始定义 query:String，模型新增 query 并引用开始输入，提示词使用该变量，结束映射实际输出。将输入从“返回苹果”换成“返回鸡蛋”，确认输出随参数变化。接着发布，用官方给出的实际调用结构从服务端重跑；不要把业务 JSON 示例误作平台 API 的完整请求体。

**查错顺序。** 看报错节点 → 核对输入真实值与类型 → 查权限／URL／模型 → 核对已发布版本 → 最后调整提示词。HTTP 节点响应 body 可能还需按实际输出解析。密钥只留在受控服务端或平台凭据配置，不写在前端、报告或录屏中。

## 3. 官方学习资料与平台限制

| 资料 | 用于哪项操作 |
| --- | --- |
| [低代码开发流程](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0001.html) | 理解应用类型与开发顺序 |
| [开通服务](https://support.huaweicloud.com/qs-agentarts/agentarts_04_0000.html) | 检查工作空间、区域和模型权限 |
| [创建工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0047.html) | 新建和调试工作流 |
| [开始节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0060.html) | 声明字段及类型 |
| [大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html) | 变量引用、提示词和输出 |
| [结束节点](https://support.huaweicloud.com/lowcode-agentarts/end_node.html) | 输出映射 |
| [HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html) | 调用 FastAPI 工具 |
| [发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html) | 形成可调用版本 |
| [运行时 API](https://support.huaweicloud.com/api-agentarts/InvokeRuntime.html) | 核对实际 endpoint 和请求结构 |
| [创建并配置多智能体](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0106.html) | 配置子流程与全局状态 |
| [多智能体 API 发布](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0108.html) | 外部调用统一入口 |
| [图像工作流 API 示例](https://support.huaweicloud.com/api-agentarts/agentarts_07_0048.html) | 图片输入与模型正式调用条件 |
| [知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html) | 检索词、来源与召回结果 |

2026-10-23 已复核本轮用到的模型、HTTP、多智能体、图片 API 和知识检索文档。菜单、模型和资源是否可用以实际账号为准；项目资产名称、提示词与样例是本项目设计，并非官方预置模板。

- HTTP 节点只支持 GET/POST，域名为固定配置，采用 API Key；不支持流式接口，响应等待不超过 50 秒。后台长任务由 A 的任务机制承担。见[HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)。
- 模型节点官方不支持失败自动重试；不要寻找一个“自动重试开关”。失败恢复由外部任务与幂等机制配合。见[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)。
- 多智能体全局输入／变量支持标量，同名同类型输出才更新对应全局值；结束阶段需显式配置。见[创建并配置多智能体](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0106.html)。
- 知识检索输入 query 是 String，输出 output_list 是片段对象数组；引用实际输出而非写死文档。见[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)。
- 图像 API 使用云端可访问图片引用；本地文件路径不能直接作为图片 URL，具体大小、额度和模型正式调用条件按[图像工作流 API 示例](https://support.huaweicloud.com/api-agentarts/agentarts_07_0048.html)核对。不要为方便把整个 OBS 桶设为公开。

## 4. 三天节点总览与预算

| 节点 | 日期 | 学习h | 实现／配置h | 联调验收h | 缓冲h | 合计h |
| --- | --- | --- | --- | --- | --- | --- |
| S1／D1—D3 | 10-24—10-26 | 4 | 4 | 1 | 0 | 9 |
| S2／D4—D6 | 10-27—10-29 | 2 | 5 | 2 | 0 | 9 |
| S3／D7—D9 | 10-30—11-01 | 1 | 4 | 1 | 2 | 8 |
| S4／D10—D12 | 11-02—11-04 | 1 | 6 | 2 | 0 | 9 |
| S5／D13—D15 | 11-05—11-07 | 1 | 4 | 1 | 2 | 8 |
| S6／D16—D18 | 11-08—11-10 | 0 | 6 | 3 | 0 | 9 |
| S7／D19—D21 | 11-11—11-13 | 0 | 3 | 3 | 2 | 8 |
| S8／D22—D24 | 11-14—11-16 | 1 | 5 | 3 | 0 | 9 |
| S9／D25—D27 | 11-17—11-19 | 0 | 5 | 4 | 0 | 9 |
| S10／D28—D30 | 11-20—11-22 | 1 | 5 | 0 | 2 | 8 |
| S11／D31—D33 | 11-23—11-25 | 0 | 5 | 4 | 0 | 9 |
| S12／D34—D36 | 11-26—11-28 | 1 | 2 | 3 | 2 | 8 |
| S13／D37—D39 | 11-29—12-01 | 0 | 8 | 1 | 0 | 9 |
| S14／D40—D42 | 12-02—12-04 | 0 | 0 | 6 | 2 | 8 |
| 六周合计 | 42 天 | 12 | 62 | 34 | 12 | 120 |

前三周逐节点工时直接继承主方案。后三周每周仍是学习 1h、实现 10h、联调 7h、缓冲 2h；三天节点跨周时不可把节点总时数再按周重复相加。

后三周的每日工时分配（同一套时间分别用于本人任务）：D22 学习1+实现2，D23 实现3，D24 联调3；D25 实现3，D26 实现2+联调1，D27 联调3，D28 缓冲2。D29 学习1+实现2，D30 实现3，D31 实现3，D32 实现2+联调1，D33 联调3，D34 联调3，D35 缓冲2。D36 学习1+实现2，D37 实现3，D38 实现3，D39 实现2+联调1，D40 联调3，D41 联调3，D42 缓冲2。每周正好 20h，资料整理和录制按相应实现／联调时段执行。

## 5. 前三周：从零开始到 MVP

### S1：D1—D3（10-24—10-26）

工时：学习 4h；实现 4h；联调验收 1h；缓冲 0h。

学习：L01—L05、L09；目标是会传图、引用变量、发布和外部调用。

- [ ] D1：核查账号与模型，先完成一次文本最小工作流。
- [ ] D2：按主方案第 12.1 节配置 WF_VISION，测试生鲜、熟食、零食和黑袋。
- [ ] D3：提交、部署，通过实际 API 调用；将输入输出样例和版本交给 A。

交付：WF_VISION v0.1、4 类开发输入、API 调用证据。

验收：黑袋输出 unknown；模型不编造制作时间和克数；A 能复用你的调用说明。

**本段只读这些官方资料：** [低代码开发流程](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0001.html)、[开通服务](https://support.huaweicloud.com/qs-agentarts/agentarts_04_0000.html)、[创建工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0047.html)、[开始节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0060.html)、[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)、[结束节点](https://support.huaweicloud.com/lowcode-agentarts/end_node.html)、[图像工作流 API 示例](https://support.huaweicloud.com/api-agentarts/agentarts_07_0048.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)。

**具体怎么做：**

1. **D1 先完成文本练习。** 在已授权工作空间创建测试工作流，开始节点增加 query:String。大模型节点新增 query 输入，使用变量选择器引用 START.query，在提示词中使用该输入；结束节点显式映射模型输出。传入两句不同文本，确认结果随输入变化，而不是一直读取写死的示例。
2. **D2 将练习改为真实识图。** 建立 WF_VISION；开始节点含 request_id、event_id、query、direction，以及 Array<File> 类型的图片输入。按官方图片示例连接视觉输入，模型选择账号实际可调用的多模态模型。不能把普通文本模型名称改成“视觉”就认为支持图片。
3. **配置输出。** 使用 status、items、missing_fields、question；items 内名称是开放字符串。嵌套结构若受界面限制，保留 JSON 文本交 A 校验，不把字符串当成已解析对象。不要使用平台保留字段 raw_output 作为自定义输出名。
4. **D3 发布后再验收。** 按平台发布页取得真实鉴权方式、endpoint、runtime_name 和版本；由 A 的服务端或获授权测试环境按官方示例调用。控制台预览与发布 API 分别记录。坏图地址、无视觉模型权限等必须记为失败。

识图提示词练习：只描述图片可见证据；名称不受商品目录限制；业务分类为 fresh／leftover／snack／unknown；不透明袋不猜内容；direction 沿用时序证据；不编造日期、克数或安全结论。拿可见生鲜、熟食、零食和黑袋逐一检查，不以模型自报置信度作为正确率。

**交接：** 交 A：真实图引用、开始节点字段、标准化输出、发布版本及一次外部调用 Trace。C 复核黑袋和证据不足样例。

### S2：D4—D6（10-27—10-29）

工时：学习 2h；实现 5h；联调验收 2h；缓冲 0h。

学习：L04、L06，重点是模型 JSON 及 HTTP body 解析。

- [ ] D4：完善 WF_VISION 的 unknown、非法字段和坏图分支。
- [ ] D5：创建 WF_MEAL，先用标为模拟的 context 样例完成节点配置；按 N01 用 S2 实现工时内 3h 交一个简单工具适配草稿及成功／错误样例，A 审查合入。
- [ ] D6：切换到 A 的真实库存工具，发布 WF_MEAL 查询分支与 WF_FALLBACK。

交付：节点映射表、真实只读工具调用、错误分支。

验收：库存回答来自工具；模拟与真实调用区分；字段名和类型与 A 的契约一致。

**本段只读这些官方资料：** [大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)、[HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)。

**具体怎么做：**

1. **D4 补齐失败路径。** 分别输入不可访问图片、可见但未登记零食、黑袋、方向 ambiguous。未登记可以识别名称；黑袋进入 need_input；下载失败应显式 failed，不能伪装成“什么也没有”。
2. **D5 配只读工具。** WF_MEAL 先建 START → READ_CONTEXT → 答复 → END。HTTP 使用 POST、A 提供的固定域名和 /tools/context 路径；request_id/context_id 引用开始节点，认证使用服务端保存的 API Key。模拟响应必须标记 mock，D6 切换真实接口。
3. **同日完成 3h 草稿交接。** 与 A 选择一个已冻结的简单工具，写请求／响应结构与成功、缺参、失败样例；可交 Pydantic 结构或适配草稿。A 审查合入，不能自行改生产库、配置或创建第二套接口约定。该 3h 属于本阶段实现 5h。
4. **D6 对齐 body 类型。** 打开一次真实 HTTP 输出，看 body 是字符串还是对象；必要时解析后再引用。401/403、超时、服务错误均不得解释为空库存。WF_FALLBACK 对超范围问题说明当前支持事项并结束。

固定域名和路径使用平台表单配置，工具参数放请求体。HTTP 节点不支持流式接口，最长等待 50 秒；耗时操作让 A 的任务接口快速返回状态，不能让一个工具阻塞整条链路等待长视频处理。

**交接：** 交 A：一个适配草稿和实际节点字段映射；交 C：真实库存响应、错误响应和兜底输出，作为复核输入依据。

### S3：D7—D9（10-30—11-01）

工时：学习 1h；实现 4h；联调验收 1h；缓冲 2h。

学习：L08，重点是标量变量、子工作流和结束阶段。

- [ ] D7：保留缓冲，优先解决发布调用而非新增节点。
- [ ] D8：创建 MAS_FRIDGE，挂载 WF_MEAL、WF_HEALTH，配默认和结束工作流。
- [ ] D9：运行两类意图和不明意图，联合 A 验证实际发布 API。

交付：多智能体入口 v0.1、意图表、版本与 Trace。

验收：菜单中的“继续”不被当成固定顺序指令；context_id/request_id 不丢失；库存、健康与默认分支可辨识。

**本段只读这些官方资料：** [创建并配置多智能体](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0106.html)、[多智能体执行范式](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0105.html)、[多智能体 API 发布](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0108.html)。

**具体怎么做：**

1. **D7 只处理阻塞。** 这一天是 2h 缓冲，不安排额外课程或新模块。
2. **D8 检查前置发布。** 确认 WF_MEAL、C 的 WF_HEALTH/WF_REVIEW_END 和 WF_FALLBACK 均已发布，再进入“开发中心 → 智能体管理 → 多智能体”创建 MAS_FRIDGE；菜单以账号实际版本为准。
3. **配置输入与状态。** 输入 request_id/context_id/query。全局状态用 String：result_ref、domain、stage、review_status；同名同类型子工作流输出才可正确更新状态，复杂对象由后端引用获取。开始新请求时重置旧草稿状态。
4. **写清意图和收尾。** WF_MEAL 负责库存、近期食物、做饭和剩菜改造；WF_HEALTH 负责偏好与健康目标；默认分支处理不明确或超范围。结束工作流挂 C 的 WF_REVIEW_END，按 stage 决定复核，不靠控制器“继续”碰巧实现固定顺序。
5. **D9 做交叉对话。** 依次说“冰箱有什么”“我想少吃花生”“今晚做什么”“算了取消”“帮我处理无关任务”。检查路由、result_ref 清空和外部 API，而不仅看最终文字是否流畅。

A 维护用户 thread_id 与历史 context；本方案每轮使用绑定 request_id 的新平台 session_id，避免旧全局状态串用。用户补充上轮问题时由后端关联待补充引用，不靠模型猜是哪一份草稿。

**交接：** 交 A/C：意图表、状态字典、子工作流版本、路由样例；D9 与 A 记录真实库存闭环及条件预案触发情况。

### S4：D10—D12（11-02—11-04）

工时：学习 1h；实现 6h；联调验收 2h；缓冲 0h。

学习：L04、L07 的检索输出引用和结构化候选。

- [ ] D10：WF_MEAL 读取库存与画像、生成检索词、引用 KB_RECIPES。
- [ ] D11：生成复热／改造／新做候选，比较补料和时间，调用计算与校验。
- [ ] D12：保存草稿并交结束工作流；在本阶段实现 6h 中用 2h 配至多一次修订，减少重复候选措辞打磨；外部接口演示一次“剩饭魔术师”。

交付：完整菜谱工作流 v0.2、候选样例和失败 Trace。

验收：有据引用实际批次和模板；信息不足会提问；复核失败不把草稿直接发作最终建议。

**本段只读这些官方资料：** [大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)、[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)、[HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)。

**具体怎么做：**

1. **D10 搭菜谱数据链。** READ_CONTEXT 读取真实库存、近期候选、偏好、目标与限制；构造 String 检索词，引用 C 的 KB_RECIPES。把实际命中的内容传给规划模型，不只在提示词中写“使用知识库”。
2. **D11 生成可比较候选。** 对复热、改造、新做说明适用原因、实际批次、用量、用时和需补材料；没有足够事实时返回 missing_fields。菜谱引用的是库存快照中的批次，不能凭通用知识添加不存在的食材。
3. **调用确定性工具。** /tools/nutrition-estimate 做来源明确的估算，/tools/proposals/validate 做规则检查；模型负责规划和解释，算术、库存、禁忌与版本由工具约束。将草稿保存至 /tools/proposals 后返回真实 result_ref。
4. **D12 与 C 实现有界修订。** B 用本阶段实现预算中的 2h 配修订生成：输入原草稿、具体问题及不变约束，生成新版本；C 重跑同一规则和语义检查。采用展开的单次修订路径，不依赖“继续”或无限循环；能否复用子流程按账号实际能力配置，不预设一个不存在的调用节点。
5. **用失败证明边界。** 可修复的步骤矛盾最多改一次；库存不够、禁忌无法满足、缺少份量等不能靠改写绕过。第二次仍失败则 blocked/need_input。没有用户确认不擅自写成已制作或已摄入。

**交接：** 交 C：草稿版本、来源及实际问题；交 A：result_ref/domain/stage/reply；保留一次初检失败—修订—重验的实际记录。

### S5：D13—D15（11-05—11-07）

工时：学习 1h；实现 4h；联调验收 1h；缓冲 2h。

学习：上下文刷新和长请求任务状态。

- [ ] D13：对话解释只引用工具营养结果，支持无可用批次和目标变更后的重查。
- [ ] D14：保留缓冲，不开始额外训练或新框架。
- [ ] D15：完成取消、待输入、工具失败与过期草稿的处理，锁定 MVP 意图范围。

交付：对话和路由 v0.3、异常输出表。

验收：没有工具成功结果时不声称已计算热量；用户取消不执行确认；失败可定位到请求。

**本段只读这些官方资料：** [HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)、[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)。

**具体怎么做：**

1. **D13 接营养解释。** 取出零食后的解释只引用工具计算结果及来源。未知商品可以识别为饼干等通用名称，但品牌、标签或份量不明时不能套用另一商品的热量。
2. **刷新上下文。** 用户修改目标、库存发生变化或三小时候选过期后重新读取 context；不把旧草稿继续当成最新建议。取出、接受菜谱、制作和摄入分别表达。
3. **D14 保留 2h 缓冲。** 不追加新框架、全量商品库或训练任务。
4. **D15 补状态。** cancelled、need_input、failed、draft_ready 和过期草稿分别返回；终稿内容必须对应已复核版本，用户取消不得自动确认。

与 A 验证：明确标签和份量时有预计值；缺标签时补问；没有可用批次时说明；工具失败时请求可追踪。若 N05 已按条件启用，记录零食完整联通移至 W4，不能假称本阶段已通过全功能验收。

**交接：** 交 A/C：锁定的意图表、异常状态映射、健康目标修改后重新规划示例。

### S6：D16—D18（11-08—11-10）

工时：学习 0h；实现 6h；联调验收 3h；缓冲 0h。

学习：复用前面官方文档定位具体问题。

- [ ] D16：逐个调用发布版资产，核对变量、引用、模型、版本与鉴权。
- [ ] D17：修正常／未知／失败／取消路径，保持终稿来自审核后的结果。
- [ ] D18：冻结 WF_VISION、WF_MEAL、MAS 和默认分支，完成平台配置说明。

交付：资产版本清单、外部调用样例、截图与 Trace。

验收：前端状态与发布版实际结果一致；没有把控制台旧版本截图当新版本成功证明。

**本段只读这些官方资料：** [发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)、[多智能体 API 发布](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0108.html)、[运行时 API](https://support.huaweicloud.com/api-agentarts/InvokeRuntime.html)。

**具体怎么做：**

1. **D16 逐个外部调用发布版。** 对 WF_VISION、WF_MEAL、WF_FALLBACK、MAS_FRIDGE 核查模型、变量引用、图片地址、鉴权和版本；与 C 的工作流按同一版本表对齐。
2. **D17 修跨分支缺陷。** 包括识图未知、工具失败、用户取消、复核阻断、一次修订后停止。先修字段和版本问题，不反复改提示词掩盖接口错误。
3. **D18 冻结。** 记录节点配置、版本、模型、接口契约、最后一次成功输入、实际输出及 Trace。冻结后只修影响正确性的缺陷，并更新版本。

模型节点官方不支持失败自动重试；外部任务机制由 A 实现，失败可重试不等于业务可重复提交。C 验证一次真实夜间调用时，B 检查发布资产及参数，不接管 scheduler 或数据库工作。

**交接：** 交 A/C：B 全部发布资产清单和部署调用说明；不使用旧预览截图证明新版本运行。

### S7：D19—D21（11-11—11-13）

工时：学习 0h；实现 3h；联调验收 3h；缓冲 2h。

学习：检查发布、版本与调用说明即可。

- [ ] D19：整理 B 的节点配置、模型与变量映射、接口样例。
- [ ] D20：录制真实平台调用及规划—复核链路，交叉检查 C 的说明。
- [ ] D21：保留补救窗口，避免临交付更换模型或入口形态。

交付：平台重建说明、运行证据、完整对话样例。

验收：A 或 C 能照说明调用，Trace 中确有工具和结束复核；不把模型节点数当作独立 Agent 数。

**本段只读这些官方资料：** [发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)、[运行时 API](https://support.huaweicloud.com/api-agentarts/InvokeRuntime.html)。

**具体怎么做：**

1. **D19 整理重建手册。** 按“建输入 → 配模型／工具 → 映射输出 → 测试 → 发布”记录；只展示已脱敏配置，不写真实密钥。
2. **D20 由 A 或 C 按说明调用。** B 观察并修说明缺口，执行识图、查询、做饭、复核、健康和取消路径，留一次新会话完整演示。真实设备与录像回放分开标记。
3. **D21 只保留 2h 补救。** 不临时更换模型或入口形态，不将新功能挤入缓冲。

验收结论写明通过、失败、未测和人工帮助。采用 N05 时只称核心链路 MVP，标出 F07/F06 的 W4 补齐项；没触发时按全功能 MVP 标准检查。

**交接：** 交团队：可复现调用说明、演示素材、版本表与缺陷清单。

## 6. 后三周：完善、独立评测与比赛材料

N02/N04/N05 按已批准条件执行，触发记录不等于重新申请批准。N05 触发时先补完整零食与夜间链路，再扩数据；N04 仅在相似盒实测混淆显著时由 A 接可选编号，B/C 在已有联调时段验证，不另加硬件任务。

### S8：D22—D24（11-14—11-16）

工时：学习 1h；实现 5h；联调验收 3h；缓冲 0h。

学习：真实发布缺陷优先；预案触发时不先扩充演示花样。 资料：[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)、[HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D22：复盘 D21 缺陷与预案记录；若 N05 已触发，优先核对零食／夜间待发布接口和输入。
- [ ] D23：修相关工作流与字段映射，配合 C 接上尚缺的云端调用；未触发预案则修当前路由与修订问题。
- [ ] D24：与 A/C 实际调用并记录全功能补齐进度；不可用的分支继续明示。

交付与验收：提交修复版本和调用记录；正文“已完成”须有实际 Trace。

### S9：D25—D27（11-17—11-19）

工时：学习 0h；实现 5h；联调验收 4h；缓冲 0h。

学习：复用检索与状态知识，不另学新框架。 资料：[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)、[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D25：加入未登记常见食品与零食的验证输入，检查名称是否被意外限制。
- [ ] D26：处理多轮补问、不同意图和一次修订后终止；检查保存的新版本引用。
- [ ] D27：与 C 用扩充资料回归菜谱；记录误路由、拒绝和人工帮助。

交付与验收：开放识别与已登记样本分别统计；不靠提前录入商品通过测试。

### S10：D28—D30（11-20—11-22）

工时：学习 1h；实现 5h；联调验收 0h；缓冲 2h。

学习：区分开发集、验收集、独立封存集和对照实验。 资料：[评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D28：D28 仅保留 2h 周缓冲。
- [ ] D29：学习当周评测方法；与 C 固定基线和完整系统的共同输入、版本与检查标准。
- [ ] D30：建立测试运行配置和结果表；封存独立输入，不能见结果后改规则。

交付与验收：交可运行的对照流程和冻结记录，不预填性能提升。

### S11：D31—D33（11-23—11-25）

工时：学习 0h；实现 5h；联调验收 4h；缓冲 0h。

学习：不同配置使用相同可用数据；比较项和分母在运行前明确。 资料：[评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)、[运行时 API](https://support.huaweicloud.com/api-agentarts/InvokeRuntime.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D31：运行同条件菜谱基线，保存实际输入、工具可用范围与输出。
- [ ] D32：运行完整系统及已确认协作对照，记录时延、调用与失败。
- [ ] D33：与 C 对齐正确、可用、拒绝和人工介入结果，记录比较的限制。

交付与验收：结果可按输入和版本复查，失败没有从分母剔除。

### S12：D34—D36（11-26—11-28）

工时：学习 1h；实现 2h；联调验收 3h；缓冲 2h。

学习：把效果证据转成可重建资产说明，少量学习仍计周预算。 资料：[评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D34：复核评测差异和缺陷，保存原版本结果；修复版另记回归，不覆盖原成绩。
- [ ] D35：D35 仅保留 2h 周缓冲。
- [ ] D36：进入第六周：学习重建检查点，列所需工作空间、模型、工具与发布资源。

交付与验收：交评测附录与重建目录；不把整改后的题当未见题。

### S13：D37—D39（11-29—12-01）

工时：学习 0h；实现 8h；联调验收 1h；缓冲 0h。

学习：复用现有平台文档，只补重建阻塞知识。 资料：[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)、[多智能体 API 发布](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0108.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D37：按说明核查 WF_VISION/WF_MEAL/MAS_FRIDGE 的配置与依赖。
- [ ] D38：与 C 互查变量和权限，修重建说明或缺失的配置记录。
- [ ] D39：录制真实平台链路，展示输入、工具、复核和输出并保存版本。

交付与验收：材料体现实际 AgentArts 编排，不用视频替代可交互页面。

### S14：D40—D42（12-02—12-04）

工时：学习 0h；实现 0h；联调验收 6h；缓冲 2h。

学习：核对正式赛题提交格式和通知，不能把报名截止当作品截止。 资料：[运行时 API](https://support.huaweicloud.com/api-agentarts/InvokeRuntime.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D40：由非作者按说明复现，B 记录卡点而不代替所有操作。
- [ ] D41：与 A/C 核对页面、架构、版本、Trace 和材料一致性。
- [ ] D42：D42 仅保留 2h 周缓冲与交付补救。

交付与验收：交最终资产表、重建说明、调用样例、视频与已知限制。

## 7. B 的最小节点配置与输入输出样例

以下是业务字段示例，不是平台 API 的完整请求／响应外壳。平台请求结构、图片 Array<File> 封装与鉴权以实际发布接口和官方示例为准；示例引用均非已存在的生产资源。

### 7.1 WF_VISION

| 节点 | 配置 | 验收检查 |
| --- | --- | --- |
| START | request_id/event_id/query/direction 为 String；image 为图片数组 | 实际图片能进入视觉输入 |
| VLM_INSPECT | 引用 image 及其他输入，输出开放名称、分类和缺失字段 | 未登记常见食品可识别；袋内不能猜 |
| END | 显式返回 status/items/missing_fields/question | 外部 API 与控制台字段一致 |

输入的业务上下文示例（图片在平台支持的视觉字段另行映射）：

```json
{"request_id":"req_demo_01","event_id":"evt_demo_01","query":"只识别可见食品","direction":"in"}
```

可见但未登记饼干的标准化输出示例：

```json
{"status":"recognized","items":[{"name":"饼干","category":"snack","quantity":null,"unit":null,"quantity_basis":null,"cooked_at":null,"freshness_observation":"仅识别外观，不能判断安全"}],"missing_fields":["quantity"],"question":"请补充数量或份量；如需预计热量，请提供可读标签。"}
```

status 表示内容身份识别状态；recognized 可以同时缺少份量。品牌、具体规格和热量不在证据中时不填造值；与 A 的结构契约一致后才能上线。

### 7.2 WF_MEAL 与统一入口

```text
START → READ_CONTEXT → SEARCH_QUERY → RETRIEVE_RECIPES
      → PLAN → ESTIMATE_AND_VALIDATE → SAVE_PROPOSAL → END
MAS_FRIDGE 的结束阶段 → C 的 WF_REVIEW_END
```

| 节点 | 输入映射重点 | 输出／分支 |
| --- | --- | --- |
| READ_CONTEXT | request_id/context_id 引用 START；POST /tools/context | 读实际库存和画像，失败不继续假规划 |
| RETRIEVE_RECIPES | query 引用 String 检索词 | 实际 output_list 进入 PLAN |
| PLAN | 库存批次、近期候选、来源、限制、目标 | 复热／改造／新做候选或补问 |
| ESTIMATE_AND_VALIDATE | 明确用量与来源；调用 A 的工具 | 有缺失则补问，有硬冲突不得当可执行结果 |
| SAVE_PROPOSAL | POST /tools/proposals，保存实际 payload | 返回真实 result_ref 和版本 |
| END | result_ref/domain/stage/reply | draft_ready 交收尾复核，不等于用户已确认 |

用户请求样例：

```json
{"request_id":"req_meal_demo","context_id":"ctx_demo","query":"用刚取出的剩饭和冰箱现有食材，帮我安排今晚一餐，不加花生。"}
```

保存草稿成功后的业务输出示例：

```json
{"result_ref":"proposal_demo_001","domain":"meal","stage":"draft_ready","reply":"已生成待复核草稿，等待复核后展示。"}
```

只有真实工具成功保存时才能出现非空 result_ref。最终回复使用 C 保存的审核状态和对应版本，不能拿审核前生成的文字直接覆盖审核结论。

### 7.3 B 的必过用例

| 用例 | 预期行为 |
| --- | --- |
| 未登记常见食品／零食 | 云端可返回开放名称，不因目录无 ID 拒绝 |
| 黑袋、坏图 URL | 前者补问，后者显式失败，均不编造内容 |
| 工具 401 或超时 | 不回答空库存或假成功 |
| 先做饭后改健康目标 | 路由正确，无上轮 result_ref 串用 |
| 取消与普通库存查询 | 不创建需要执行的菜谱确认 |
| 库存不够仍要求做菜 | 保留硬限制，补问或阻断 |
| 可修复矛盾、两次都失败 | 至多一次自动修订，版本重验，失败停止 |
| 外部调用新发布版本 | 字段、版本、模型和 Trace 可核对 |

## 8. 每节点的交付模板与阻塞处理

每段提交：资产名与版本、节点图、模型与输入输出映射、实际请求和脱敏结果、通过／失败／未测、Trace、A/C 依赖、已用工时与下一段阻塞。现成文件维护在同一目录，不要求每阶段另写长报告；文档工作已计入预算。

D3 看外部识图 API，D6 看真实工具，D9 看库存与入口，D12 看剩饭魔术师和一次修订，D18 冻结，D20 验收，D21 缓冲。条件预案照主方案第 7.4 节执行并记录，不再重复征求批准。当前本文是任务路线，不代表已建资产或已通过测试。
