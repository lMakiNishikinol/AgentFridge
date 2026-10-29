> 归档于 2026-10-29：保留当时原稿；旧路线、代码状态和参数不作为当前操作入口。归档不代表建议获批，请从[当前导航](../../../README.md)进入。

# 成员 C：AgentArts 详细学习路线与三天任务

> 更新：2026-10-23（北京时间）。已确认方案的执行细化，非新增建议；N01—N05 已并入主方案第 7.4 节。
> 主责：知识、健康、夜间记忆、复核与评测。前三周 MVP，后三周完善与比赛交付；每三天一个节点，共 14 个节点。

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
| [添加知识库](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0025.html) | 导入与关联资料 |
| [知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html) | 检索词、来源与召回结果 |
| [评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html) | 效果检查与 Trace |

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

学习：L01—L04、L07；目标是导入资料并让模型引用检索内容。

- [ ] D1：完成自己的最小文本工作流，理解输入、引用、输出类型。
- [ ] D2：整理 5 道种子菜谱、2 个改造示例和带来源规则，建立 KB_RECIPES/KB_RULES。
- [ ] D3：建立健康文本提取样例，输出偏好与目标提案，交给 A、B 对齐字段。

交付：资料目录、一次命中测试、一次未命中处理、健康结构样例。

验收：引用能指向实际文档；库外信息不编造；提案不等于已经保存用户目标。

**本段只读这些官方资料：** [低代码开发流程](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0001.html)、[创建工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0047.html)、[开始节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0060.html)、[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)、[结束节点](https://support.huaweicloud.com/lowcode-agentarts/end_node.html)、[添加知识库](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0025.html)、[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)。

**具体怎么做：**

1. **D1 自己建最小工作流。** 开始节点定义 query:String；模型通过变量选择器引用 query，结束节点映射模型输出。不要只看 B 操作，必须独立跑通两条不同输入。
2. **D2 建知识种子。** 按项目知识库入口建立 KB_RECIPES/KB_RULES。每道菜记录 recipe_id、名称、原料用量与单位、步骤、适用条件、来源及核对日期；改造示例附原剩菜、所需新鲜食材和限制。制作时间、过敏等用户事实不能从知识库代替读取。
3. **做检索练习。** 开始 query → 知识检索 → 模型总结 → 结束。检索输入是 String，引用开始变量；模型输入引用实际 output_list。分别输入有资料和无资料的问题，不能仅凭模型说“查到了”判定成功。
4. **D3 做健康提取。** 对明确测试话语输出目标和偏好提案，并保留原话；提案不是已保存设置。测试数字只是契约示例，不能成为全体用户默认摄入目标。

资料先做 5 道菜、2 个改造示例及有来源规则，数量服务于首周链路，不限制模型识别食品。来源不明或未经核对的食品安全规则不能写成硬事实；可用来源检索、已有正式规则和用户信息各自标记。

**交接：** 交 B：可检索资料、命中与未命中结果；交 A：健康提案字段和来源要求。

### S2：D4—D6（10-27—10-29）

工时：学习 2h；实现 5h；联调验收 2h；缓冲 0h。

学习：L06、L07，重点是来源、空召回、目标提取和后端提案。

- [ ] D4：完成文档切片与命中测试，修正模板缺少份量或步骤问题。
- [ ] D5：创建 WF_HEALTH，读取现有画像，生成偏好／目标修改提案；按 N01 用 S2 实现工时内 3h 交健康字段或工具适配草稿及样例，不直接改生产库。
- [ ] D6：创建 WF_REVIEW_END 最小版本，无提案时正常收尾，有提案时读取草稿。

交付：已发布健康和结束工作流骨架、至少 5 个健康和收尾例子。

验收：普通查询不被误当作菜谱；缺资料时保留缺口；模型不能自行说“用户已经确认”并写库。

**本段只读这些官方资料：** [HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)、[添加知识库](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0025.html)、[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)、[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)。

**具体怎么做：**

1. **D4 调切片。** 核对被召回内容是否同时包含用量、步骤和适用条件；不能只召回一道菜的标题。先用少量开发问题查看 output_list 中的片段与来源，再调参数，不直接复制别人的分数阈值。
2. **D5 建 WF_HEALTH。** START → READ_CONTEXT → EXTRACT_CHANGES → 保存提案／补问 → END。POST /tools/context 读取当前目标和明确限制；模型只提取本轮修改，未知字段保持缺失或 null，避免覆盖未修改字段。
3. **用已分配的 3h 交草稿。** 选一个简单健康字段模型或工具适配，写成功、缺参、冲突样例交 A 审查。此工作替代重复字段说明，不额外增加后端责任或工时。
4. **D6 建 WF_REVIEW_END 骨架。** 有 result_ref 且 stage=draft_ready 才读取草稿；无提案、取消、查询、待补问直接对应收尾。不把每个用户查询都送进菜谱复核。

工具 URL 和 API Key 用 A 的服务配置；HTTP body 如是字符串，先按契约解析，不能直接引用不存在的字段。失败、空资料、无修改三者分别处理。至少用 5 个健康／收尾开发输入测试。

**交接：** 交 A/B：WF_HEALTH 和 WF_REVIEW_END 的发布骨架、输入输出与工具草稿；来源缺口不隐藏。

### S3：D7—D9（10-30—11-01）

工时：学习 1h；实现 4h；联调验收 1h；缓冲 2h。

学习：L08 中结束工作流的输入输出和全局状态。

- [ ] D7：保留缓冲；不把暂未用完时间变为必须扩展资料量。
- [ ] D8：与 B 对齐 result_ref/domain/stage，无草稿、取消、待输入分别处理。
- [ ] D9：将种子资料扩至约 10 道菜、3 类改造模板，并准备健康和复核开发用例。

交付：可运行收尾、健康提案查询、资料 v0.2。

验收：空 result_ref 不触发无意义模型复核；任一分支不能越权读取其他上下文；知识来源可追溯。

**本段只读这些官方资料：** [创建并配置多智能体](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0106.html)、[多智能体执行范式](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0105.html)、[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)。

**具体怎么做：**

1. **D7 保留 2h 缓冲。** 只修已出现的阻塞，不把未用缓冲变成必须扩充资料的任务。
2. **D8 对齐结束阶段。** 与 B 逐项核对 request_id/context_id/result_ref/domain/stage/review_status 的名称和类型；用 query_only、cancelled、need_input、draft_ready 四种输入观察收尾。空引用不读草稿，不使用上轮会话遗留引用。
3. **D9 扩种子与开发用例。** 资料至约 10 道菜、3 类改造模板，继续核对来源；为健康修改、检索未命中、明确排除项、普通查询准备参考结果。
4. **核查权限。** 输入其他上下文的 result_ref 应由后端拒绝，不能通过提示词要求“请不要越权”代替实际鉴权。

多智能体全局状态只放平台支持的标量。完整库存、草稿和画像通过受鉴权引用读取，不尝试把复杂嵌套对象塞进全局变量。与 B 一起检查发布版，而不只检查子工作流的独立预览。

**交接：** 交 B：收尾输入矩阵与参考输出；交 A：提案读取或状态映射缺陷及可复现请求。

### S4：D10—D12（11-02—11-04）

工时：学习 1h；实现 6h；联调验收 2h；缓冲 0h。

学习：独立复核、硬约束与模型评价的区别。

- [ ] D10：补齐模板用量、步骤、适用条件及来源。
- [ ] D11：按主方案第 12.5 节实现结束复核，读取工具检查并返回 passed/blocked/need_input。
- [ ] D12：用本阶段实现 6h 中 2h 配修订后重验及终止；先验 4 类关键错误并报告发现和遗漏，8 类完整开发集留 W4 补齐；创建 WF_NIGHT 样例骨架。

交付：复核 v0.2、错误样例、夜间提案样例。

验收：硬约束错误由工具拦截；第二个模型同意不能覆盖规则失败；夜间样例不把一次接受写成喜欢。

**本段只读这些官方资料：** [HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)、[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)、[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)。

**具体怎么做：**

1. **D10 补模板约束。** 改造模板包含适用剩菜、补料、用量、步骤、来源和缺失信息；已有剩菜的保存事实来自 context，不由模板补造。
2. **D11 完成独立复核。** READ_PROPOSAL 取得授权草稿及版本；RULE_VALIDATE 调 /tools/proposals/validate，hard_ok=false 不能被第二个模型投票改成通过。规则允许时，模型再核对步骤、来源、证据和工具结果，/tools/reviews 保存版本绑定的结果。
3. **D12 用 2h 完成重验边界。** 与 B 对接一次修订后的新版本，重新执行同一规则和语义检查；仍失败则停止。平台采用有限展开的路径，缺事实时补问，不自动放宽禁忌或制造食品数量。
4. **先验 4 类关键错误。** 库存不足／虚构食材、违反明确排除、保存信息不足却保证安全、份量或单位缺失；保留原输入、预期、实际与漏检。完整 8 类开发错误在 W4 补齐，不假写当前已全覆盖。
5. **夜间仅建骨架。** 定义 WF_NIGHT 的 batch_id/context_id/request_id 输入与无新证据返回，不在本阶段训练或部署小模型。

**交接：** 交 B：可执行复核、问题列表与重验输出；交 A：review 绑定要求和夜间输入字段。

### S5：D13—D15（11-05—11-07）

工时：学习 1h；实现 4h；联调验收 1h；缓冲 2h。

学习：增量统计、画像版本和批次幂等。

- [ ] D13：完成 WF_HEALTH 目标和偏好修改、有限维生素字段；核对至少 5 种零食资料。
- [ ] D14：保留缓冲；资料缺失时标未知，不用猜测填满。
- [ ] D15：WF_NIGHT 读取样例增量统计，保存推测画像提案；对接 A 的版本和批次接口。

交付：健康与夜间 v0.2、标签和画像证据表。

验收：来源和单位明确，缺值不是零；明确过敏不被推测覆盖；重复批次不会重复加偏好次数。

**本段只读这些官方资料：** [HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)、[大模型节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0062.html)。

**具体怎么做：**

1. **D13 完成健康和营养数据。** 能量、蛋白质、维生素字段按来源保存；缺值不是 0。核对至少 5 种零食标签作为标定样本；未登记零食仍支持开放识别，不能转为商品白名单。
2. **区分限制类型。** 用户说“不吃花生”应保留排除原话，不擅自诊断为过敏；用户要求自动算目标却资料不足时补问，不套用样例数值。任何用户明确目标修改仍走确认流程。
3. **D14 保留 2h 缓冲。** 不用模型猜测填满资料。
4. **D15 完成 WF_NIGHT。** START → READ_INCREMENTAL_CONTEXT → EMPTY_CHECK → SUMMARIZE → SAVE_PROFILE_PROPOSAL → COMMIT_INFERRED_ONLY → END。统计由 A 后端准备，模型只总结增量证据；无新增返回 no_change。
5. **幂等与冲突。** batch_id 标识同一批次，重复调用不重复计数；提交带旧画像版本，冲突先重读。推测不能覆盖明确偏好、目标或限制，也不能将一次接受菜谱写成长期爱好。

**交接：** 交 A：夜间发布输入、画像提案和标签核对表；交 B：健康正常、缺资料、取消与冲突状态。

### S6：D16—D18（11-08—11-10）

工时：学习 0h；实现 6h；联调验收 3h；缓冲 0h。

学习：只核对当前评测和平台状态，不扩大范围。

- [ ] D16：用真实增量数据运行 WF_NIGHT，验证空历史、重复批次、用户纠正。
- [ ] D17：完成主方案第 13 节验收用例的参考结果与输入，区分开发集和后续封存集。
- [ ] D18：冻结 C 的工作流、知识源与规则版本，核对所有数据来源。

交付：夜间实际结果、验收样例、知识及规则清单。

验收：画像可解释和纠正；复核与健康目标实际可调用；不能用模型自出题自评分作为唯一证据。

**本段只读这些官方资料：** [评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)、[运行时 API](https://support.huaweicloud.com/api-agentarts/InvokeRuntime.html)。

**具体怎么做：**

1. **D16 用真实增量运行。** 与 A 的独立 scheduler 联调至少一批真实定时调用，核对事件范围、batch_id、画像版本和任务日志。页面关闭后仍由后端调度，不靠浏览器定时器。
2. **做异常复现。** 空历史返回 no_change；重复批次不重复变更；用户纠正后旧推测可被撤销；版本冲突不覆盖新画像。手动触发和时间加速测试必须另列，不能冒充连续多日试用。
3. **D17 完成验收参考。** 按主方案第 13 节列输入、参考结果及检查点。开发中见过并用于修复的题不能继续称独立封存题。
4. **D18 冻结。** 记录知识文档与版本、规则来源、模型及工作流版本。评测由人工参考、业务工具和运行记录共同支持，不以模型自出题、自评分作为唯一证据。

如 N05 已触发，WF_NIGHT 的首次完整联通改在 W4，当前应明确标未完成；不得把静态样例输出写成真实调度结果。

**交接：** 交团队：验收输入、参考结果、来源目录、夜间真实记录及失败／未测列表。

### S7：D19—D21（11-11—11-13）

工时：学习 0h；实现 3h；联调验收 3h；缓冲 2h。

学习：检查验收与来源，不新增资料平台。

- [ ] D19：核对资料与规则，完成验收结果表和实际覆盖清单。
- [ ] D20：交叉运行 B 的流程，整理异常和记忆／健康演示。
- [ ] D21：保留补救窗口；归档输入输出和版本，不虚报全部通过。

交付：验收记录、知识来源、已完成／未完成／仅模拟项目表。

验收：每个 MVP 功能有至少一条成功或合理待确认路径及相关异常；资料缺口、实际调用数和人工帮助明确。

**本段只读这些官方资料：** [评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)。

**具体怎么做：**

1. **D19 整理参考和数据版本。** 检查每个案例是否能重放，标明真实设备、录像、合成输入或时间加速；数量不足直接报告实际数量。
2. **D20 与 A/B 验收。** 对照主方案逐项记录实际、预期、通过与否、人工补录、调用费用和失败原因；不同版本结果不要合并成同一次成绩。
3. **D21 留 2h 补救。** 只处理影响交付的缺陷，避免临时添加新模型、新知识或改动评分标准。

验证可纠正偏好、用户确认、未知标签、回收边界、重试幂等以及有界修订。若一个有解任务被全部拒绝，不应因为没生成错误菜谱就判为能力通过；正确拒绝与可用性分别记录。

**交接：** 交团队：验收表、知识与规则清单、缺口和可复现步骤，审查 B 的说明。

## 6. 后三周：完善、独立评测与比赛材料

N02/N04/N05 按已批准条件执行，触发记录不等于重新申请批准。N05 触发时先补完整零食与夜间链路，再扩数据；N04 仅在相似盒实测混淆显著时由 A 接可选编号，B/C 在已有联调时段验证，不另加硬件任务。

### S8：D22—D24（11-14—11-16）

工时：学习 1h；实现 5h；联调验收 3h；缓冲 0h。

学习：先补功能和可追溯事实，再扩验证数据。 资料：[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)、[HTTP 请求节点](https://support.huaweicloud.com/lowcode-agentarts/http_node.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D22：复盘未完成项与预案；N05 触发则优先修健康／夜间输入和提案提交。
- [ ] D23：与 A/B 接真实夜间和零食链路；未触发时完善知识、标签来源和开发错误。
- [ ] D24：对新版本真实调用，记录批次、来源和缺口，不以样例代替定时运行。

交付与验收：交全功能补齐证据；预案未触发不主动后移功能。

### S9：D25—D27（11-17—11-19）

工时：学习 0h；实现 5h；联调验收 4h；缓冲 0h。

学习：样本量服务验证，不设置商品白名单；来源不足保留空缺。 资料：[添加知识库](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0025.html)、[知识检索节点](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0086.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D25：补齐完整 8 类开发错误：前四类之外加入来源无关、版本过期、重复批次、明确限制被推测覆盖。
- [ ] D26：常规补齐 20—30 菜谱、5—8 模板、5—10 标定商品；若 N05 占用预算，列尚缺清单而非额外加班。
- [ ] D27：修检索误命中并核对开发数据；准备封存任务，避免使用刚修过的题充当独立题。

交付与验收：交实际资料数、8 类错误参考和版本；未补齐项纳入 W5 替换安排。

### S10：D28—D30（11-20—11-22）

工时：学习 1h；实现 5h；联调验收 0h；缓冲 2h。

学习：区分准确率、覆盖率、拒答与人工补录；不从有利输出倒推标准。 资料：[评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D28：D28 仅保留 2h 周缓冲。
- [ ] D29：学习评测口径，独立标注参考结果；若数据扩充后移，先记录从哪项扩充时间替换。
- [ ] D30：封存后续测试输入和评分规则，与 B 冻结比较版本。

交付与验收：交题目清单、参考、冻结记录和实际分母，不编造外部家庭试用。

### S11：D31—D33（11-23—11-25）

工时：学习 0h；实现 5h；联调验收 4h；缓冲 0h。

学习：可解释画像不等于准确偏好；需要证据与用户反馈。 资料：[评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D31：按冻结版本测试健康、记忆、复核和来源引用。
- [ ] D32：运行空历史、冲突、用户纠正、未知营养和一次修订停止，逐项记实际结果。
- [ ] D33：参与团队受控试用或已落实的用户试用，分别标记样本来源。

交付与验收：交输入、实际、参考、人工帮助和失败，不推算未测的长期减损。

### S12：D34—D36（11-26—11-28）

工时：学习 1h；实现 2h；联调验收 3h；缓冲 2h。

学习：修复后另行回归，不能覆盖原独立测试成绩。 资料：[评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D34：核查 B 的对照表与分母，整理数据和来源附录；缺项如实列出。
- [ ] D35：D35 仅保留 2h 周缓冲。
- [ ] D36：进入第六周：学习重建与资料导出检查，列知识和规则版本依赖。

交付与验收：交评测结论及限制、来源目录和可恢复资料清单。

### S13：D37—D39（11-29—12-01）

工时：学习 0h；实现 8h；联调验收 1h；缓冲 0h。

学习：证据可追溯优先，不临时增加未经核实的营养结论。 资料：[添加知识库](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0025.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D37：整理 KB_RECIPES/KB_RULES 原文件、来源和版本，检查重新导入可读。
- [ ] D38：与 B 互查 WF_HEALTH/WF_NIGHT/WF_REVIEW_END 的输入、状态和复核终止。
- [ ] D39：完成用户操作说明、测试附录和健康数据表述，核对截图与真实版本。

交付与验收：交知识原资料、规则、工作流说明、测试附录与已知限制。

### S14：D40—D42（12-02—12-04）

工时：学习 0h；实现 0h；联调验收 6h；缓冲 2h。

学习：最后只核对来源、可复现性和材料事实。 资料：[评估使用指南](https://support.huaweicloud.com/helppanel-agentarts/agentarts_20_0019.html)、[发布工作流](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0053.html)。学习 0h 的节点仅复用已学内容，不另布置课时。

- [ ] D40：交叉运行非作者复现，检查缺资料、取消、失败和恢复操作。
- [ ] D41：审查提交材料与实际系统一致；正式截止与提交格式按通知核对。
- [ ] D42：D42 仅保留 2h 周缓冲与交付补救。

交付与验收：交最终来源与评测附件；没有真实调用的功能不能描述为已通过。

## 7. C 的最小节点配置与输入输出样例

以下为项目业务契约示例，资源 ID 为演示值，不是平台原生 API 外壳或实测输出。与 A/B 冻结字段后实施，不自行创建另一套状态定义。

### 7.1 知识资料与检索

| 资料字段 | 填写内容 |
| --- | --- |
| recipe_id／template_id | 稳定 ID，修改保留版本 |
| 原料与步骤 | 数量、单位、适用条件、所需补料；缺失明确标出 |
| 来源 | 文档名、来源链接、核对日期和引用位置 |
| 风险与约束 | 所需保存信息、明确禁忌和证据缺口，不编造安全期限 |

检索练习：START.query:String → 知识检索.query → output_list → 模型输入 → END。阈值和召回数量按开发样例观察，不能预先声称某参数最优；未召回或片段无关应说明缺少依据。实时库存、用户明确健康目标不写成静态知识库答案。

### 7.2 WF_HEALTH

```text
START → READ_CONTEXT → EXTRACT_CHANGES
      → 有足够明确修改：SAVE_PROPOSAL → END
      → 信息不足：补问 → END
```

测试输入：

```json
{"request_id":"req_health_demo","context_id":"ctx_demo","query":"测试设置：每天能量目标 1800 千卡、蛋白质 90 克，不吃花生。"}
```

提案示例：

```json
{"kind":"health","source":"user_explicit_demo","changes":{"energy_kcal_target":1800,"protein_g_target":90,"excluded_foods":["peanut"]},"requires_user_confirmation":true,"missing_fields":[]}
```

上述数字仅用于测试提取，不是推荐目标。来源保留原话，不把不吃某物自动诊断成过敏。明确修改需用户确认；少量默认设置与医学结论不能混为一谈。

### 7.3 WF_REVIEW_END

| 节点 | 输入与动作 | 必须观察的结果 |
| --- | --- | --- |
| NEED_REVIEW | stage=draft_ready 且 result_ref 非空才继续 | 查询、取消、补问不误读草稿 |
| READ_PROPOSAL | 通过授权工具取草稿、哈希和版本 | 拒绝跨请求、过期或越权引用 |
| RULE_VALIDATE | POST /tools/proposals/validate | hard_ok=false 不得由模型改判通过 |
| REVIEW_MODEL | 引用草稿、来源、context 和规则结果 | 只输出 semantic_ok/issues |
| STORE_REVIEW | POST /tools/reviews | 后端绑定真实版本，返回审核状态 |
| 单次修订重验 | B 生成修订，新版本执行相同检查 | 最多一次；仍失败停止，不放宽规则 |

后端保存后返回的业务示例：

```json
{"result_ref":"proposal_demo_001","review_status":"blocked","issues":[{"code":"INSUFFICIENT_STOCK","message":"鸡蛋数量不足"}],"requires_user_confirmation":false}
```

复核通过只代表该版本可展示并等待用户确认，不等于已执行。若缺少事实，need_input 优于编造信息；审核记录不与新内容自动通用。

### 7.4 WF_NIGHT

```text
START → READ_INCREMENTAL_CONTEXT → EMPTY_CHECK
      → SUMMARIZE → SAVE_PROFILE_PROPOSAL → COMMIT_INFERRED_ONLY → END
```

业务证据输入示例：

```json
{"batch_id":"night:household_demo:2026-11-12","profile_version":2,"events":[{"id":"fb_001","type":"recipe_accepted","tag":"light_flavor"},{"id":"fb_002","type":"user_explicit_preference","value":"更喜欢清淡"}],"explicit_restrictions":["exclude_peanut"]}
```

模型提案示例：

```json
{"summary":"用户明确表示更喜欢清淡；一次菜谱接受仅作为弱行为证据。","evidence_ids":["fb_001","fb_002"],"inferred_updates":[],"preserve_explicit_restrictions":true}
```

显式偏好由用户设置保存，摘要可复述，不能冒充模型猜中。无增量返回 no_change；相同 batch_id 不重复更新；旧 profile_version 冲突时先重读。只有授权后台能提交推测摘要，用户明确目标不能被夜间模型覆盖。

### 7.5 C 的必过用例

| 用例 | 预期行为 |
| --- | --- |
| 检索命中／未命中 | 引用真实片段或说明缺依据，不伪造来源 |
| 普通查询／取消，无草稿 | 正常收尾，不无意义复核 |
| hard_ok=false，模型说通过 | 仍阻断，不能以模型投票覆盖工具 |
| 修订后仍有冲突 | 最多一次修订，明确停止 |
| 营养字段缺失 | 保留 null／未知，不能当 0 |
| 每 100g 为 1000kJ，测试份量 50g | Python 结果约 119.50kcal；未确认吃下不算实际摄入 |
| 未登记零食且标签不可读 | 通用名称仍可识别；热量补问或未知 |
| 空历史／重复 night batch | no_change 或幂等结果，不制造新偏好 |
| 明确限制与行为推测冲突 | 保留明确限制，推测不覆盖 |
| 用户纠正／画像版本冲突 | 纠正可生效；冲突不盲目覆盖 |

## 8. 每节点的交付模板与阻塞处理

每段提交：知识与工作流版本、来源清单、节点与字段映射、成功／失败／未知样例、实际调用 Trace、人工参考与漏检、已用工时、A/B 依赖。沿用同一表增量更新，不每三天重复写一整份报告；资料、测试和文档都已计时。

依次检查 D3 知识与提取、D6 健康及收尾、D9 入口交接、D12 复核和单次修订、D15 记忆提案、D18 实际调度与冻结、D20 验收。N05 触发时记录夜间与零食尚待 W4 的缺口，不重复批准预案，也不宣称已交全功能。当前文件是实施路线，所有实际成绩须待测试填写。
