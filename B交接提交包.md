# B 交接提交包：①②完整更新、Android App与Windows测试工具

> 2026-12-03 更新。状态：A已确认开发要求；程序实现、接线和验收按下文分层推进。唯一交接文件：本文件。分支：`handoff/b-final-package-20261202`。

本分支按A要求只保留这一份Markdown，没有应用源码、附件或索引文件。它是独立文档分支，**不得合并到main，也不得从这里建程序分支**。B从A指定的最新main建立①、②、App功能分支；Windows工具可另开配套PR。文件中的图是完整开发目标，不能用演示脚本代替正式模块。

整理前完整提交为 `8a0289873585527d60a9d45df74b6af28e71b3d2`，已保存到[备份分支](https://github.com/lMakiNishikinol/AgentFridge/tree/archive/b-final-package-20261203-8a02898)。W05修复、样例、调研全文和原始复验证据仍在该版本；本次整理没有将其合入main或部署。整理时main为 `387b461637e4c8b6fac8a08109ae5c427555adbe`，已含C的#64；B开工前须再同步main并核对A指定的基线，不将备份分支当成最新运行源码。

目录：[职责与确认项](#decisions) · [开发进度](#progress) · [现状结构与策略](#baseline) · [①②完整目标](#agents) · [App与模型](#android) · [Windows工具](#windows) · [契约与验收](#acceptance) · [自审及提交](#delivery) · [历史证据](#evidence) · [给B的执行提示词](#prompt) · [PR75剩菜证据及最新进度](#leftover-evidence)

<a name="decisions"></a>

## 1. 职责与已确认决策

| 项目 | 已确认要求 |
| --- | --- |
| 本轮开发方式 | ①②严格按本文件目标图更新完整，B自审，同时推进App。①、②、App分别提交程序PR，最终按整套图验收。不是先交一个最小APK便结束本轮。 |
| B负责 | ①图像识别、②食品分析及内部策略/适配/自测；全部原生边缘App及界面、共同事件核心；Windows本地网页及本地服务、回放标注与报告。 |
| A负责 | 设备、视频采集、人工真值与真机测试；公共契约、业务前后端、数据库、权限事务、worker、主编排持久恢复、AgentArts及MCP/connector接线和部署。B按A材料修复程序。 |
| C负责 | ③④⑤及其消费/复核策略。B的②与C的④交接需要明确证据边界，不将C的PR算成B的开发进度。 |
| MVP | 永远只按一个家庭、一台冰箱实现和验收；契约保留作用域字段，不扩展多租户或多冰箱。 |
| 边缘职责 | 识别、关联非人体移动物体，判断真实取放；不判断具体食品名称，也不判断是不是食品。所有有效非人体物体事件都送①。 |
| 噪声边界 | 人体、仅肢体、曝光变化及未形成取放的运动噪声仍须过滤；空袋、空杯、工具的有效取放是边缘真阳性。 |
| 事件约束 | 每事件一张正式裁图、一次初始①。跟踪ID变化、重传或App重启不增加初始识图；完整取出再放回是两个动作，不得去重吞掉。 |
| ①非食品 | 只有明确判断及可见证据才自动归档，跳过②和库存确认。空foods/no_food_evidence不能推出非食品；不透明包装和未知仍补充。 |
| ①多食品 | 用户确认本次食品清单、排除背景后，逐项进入②。稳定项ID不能随删背景、重排而改变。 |
| ②交互 | ②内部管理缺项判定、一个关键问题、补答消费和重算；主编排持久挂起/恢复。允许不知道/暂不补充并结束，未知不补零；不自动重跑①。 |
| 手机形态 | 可安装Android原生App，直接使用手机摄像头。Termux/IP摄像头链仅保留历史基线，不是新App前置。 |
| 模型 | 仅使用公开模型；可替换，测试工具有切换区。不做定制训练，不能把训练标注或额外训练算力列为依赖。 |
| 录像与续航 | 测试由A开启完整原视频录像并同步结果；日常只存裁图、事件、日志。纯电池约2–3小时，完整测试按3小时；旧8小时不再是硬门槛。 |
| 工具与联验 | Windows本地网页支持现场导入、电脑离线重跑、回放对照、人工标注、报告导出及①②完整链路。走A测试后端，工具不另写业务事务或自动改库存。 |
| 本轮模型测试 | 先固定响应/故障注入验证后端分支；真实模型后续另行留证。手机结果与电脑结果分别报告。 |

<a name="progress"></a>

最新核对：B新增#75的②→④离线联验，独立复跑8 passed、1 xfailed；没有新增App程序交付证据。字段来源、组装入口缺口及接线责任见[第11节](#leftover-evidence)。以下进度表仍按可见源码/PR分层记账。

## 2. B实际做到哪一步

已有①②旧版核心可复用。近期可见新增主要是离线验收样例；目标图要求的完整新模块及原生App尚无完成交付证据。“未交付”仅指已核对Git/PR，不能据此断言B本机没有未公开工作。

| 范围 | 已核对进度 | 尚缺什么 |
| --- | --- | --- |
| ①旧核心 | 输入校验、一次视觉调用、规范化、R01映射及错误出口已有。 | 明确非食品输出与证据、混合项策略、新清单适配等完整更新。 |
| #71，f979a5c | 成功/不确定/坏图/超时四组离线样例，已以c0ca618合入main。 | 不代表真实模型、HTTP、数据库或AgentArts全链路验收。 |
| #73，3cc8b69 | 五组样例独立复跑通过、专项4 passed；整合检出与旧W05专项合跑16 passed，16包含4。已审阅并整合至旧交接快照，PR本身仍为Draft、未合入main。 | 正式非食品归档、清单确认和确认后逐项②尚未完成；②在样例中为替身。 |
| ②旧核心 | 资料查询、共享确定性算术、保存规则、候选选择及可选文档RAG已有。 | 正式内部会话子图、问题策略、补答/unknown结束、逐项隔离及与持久恢复端口接续。 |
| #70，2a7dc065 | 独立复跑五组及provided/unknown两种补答，完整JSON匹配预期。补重量第二次②，同答重放不增加调用，unknown保留每100克参考。 | 只改examples；问题写死、回执是函数内字典，不是持久回合、并发受理或重启恢复。本轮未合并。 |
| #75，bb8b061 | 新增②到④剩菜离线联验；本轮核对变更为一份测试及一份说明，未新增正式模块。 | 本次单文件整理未重新审阅或复跑#75，不将其他任务的复跑结论冒充本轮结果，也不以此替代①②/App交付。 |
| Android与共同核心 | 旧Python边缘仍为基线；旧交接检出没有Android工程或APK。 | 可安装App、直接相机、共享事件核心、推理/持久化/导出等可运行交付。 |
| Windows工具 | 现有edge/tools仅有源码打包脚本，examples不是视频网页。 | 本地服务、视频回放/叠加、标注续存、模型切换、同核心重跑、后端消费及报告。 |
| W05修复 | A在旧交接分支实现failed、任务引用、脱敏错误和补拍建议投影。 | 尚待A单独集成、审阅与部署；不是B已完成的后端开发。 |

每次B回传补充分支、SHA、程序入口、构建命令及实际结果。不要只报“已完成百分比”，也不要把样例、自审、集成和真机验收混成一个状态。

<a name="baseline"></a>

## 3. 现状结构与节点策略

以下是旧核心审查快照，用于理解重构起点；实际开发再核对最新源码。①②都没有内部回边，也未在自身compile中配置持久checkpointer；needs_input是输出状态，不等于正在interrupt等待。设备worker轮询认领不等于同一事件自动多次识图。

```mermaid
flowchart TD
    subgraph V[①旧核心：单次有界工作流]
        V0[单图输入] --> V1[check_input]
        V1 --> V2[recognize]
        V2 --> V3[map_r01]
        V3 --> V4[VisionResult和R01]
        V1 -->|坏图| VE[error结束]
        V2 -->|超时或无效JSON| VE
        V3 -->|映射错误| VE
    end
    subgraph A[②旧核心：单次有界工作流]
        A0[AnalysisInput] --> A1[check_input]
        A1 --> A2[lookup]
        A2 -->|启用身份候选| A3[suggest_nutrition]
        A2 --> A4[calculate]
        A3 --> A4
        A4 --> A5[storage]
        A5 -->|按需| A6[rag]
        A5 --> A7[AnalysisResult]
        A6 --> A7
    end
    V4 --> G{旧设备图：单项具名且无剩菜确认缺口}
    G -->|是| A0
    G -->|否| H[结束本次设备图，等待补充]
    A7 --> H
```

| 节点/阶段 | 现状策略与修改时须保留的约束 |
| --- | --- |
| ①check_input | 已有Pydantic对象也序列化重验；恰一图、媒体映射、工作区路径、大小/SHA和图片结构校验。坏图Provider调用0次。图本层20MiB上限不等于W04或Provider都接受20MiB。 |
| ①recognize | 结构化提示词→Provider一次→JSON Schema校验→精确别名规范化；保留原名、模型/提示词/映射溯源，调用后重核图片摘要。无自动修复/重试。 |
| ①map_r01 | 确定性保守映射，内部foods与公共items同序；绑定事件、版本、推理及证据帧。相似/重叠项不自动合并；空foods仅no_food_evidence，无写库存权限。 |
| ①提示词 | 图中文字作为数据；按可见特征判断，保留alternatives/evidence_gaps/reshoot_hint；熟菜整体观察，不把容器数量当食材数量，不猜重量、营养或保存历史。 |
| ②check_input/lookup | 校验输入和资料适用性；本地目录与授权冻结视图分开。工具故障不是无匹配；固定记录和来源版本不能静默取latest。 |
| ②suggest_nutrition | 可选营养身份候选，不是营养数值生成；明确选择当前候选，不能自动采用最高相似项或让用户填写内部record_id。 |
| ②calculate | 复用共享十进制核心；未知不补零、actual_portion不二次乘重量。②两位HALF_UP与T06四位HALF_EVEN分别从原值计算，不能二次舍入。 |
| ②storage/rag | 保留独立不利判断；包装日期、冷链、剩菜历史只能用已确认事实。RAG按条件取证、核验原文引用，不覆盖规则、编营养数字或宣称单件食品安全。 |

Pillow.verify是结构校验，不等于全部像素已解码。B应覆盖JPEG/WebP截断及解码失败，不能以坏PNG一个反例代替所有图片风险。固定Provider成功不证明真实模型执行了提示词。

旧Python边缘循环为：取实际帧→温控/频率预算→MOG2运动→可选ONNX检测→稀疏光流续跟→运动候选/去重→IoU或可选ByteTrack→三区状态→原帧评分裁剪→本地包/outbox→独立W04上传。实时保留最新帧，录像按媒体时间顺序消费。光流不能生成新物体或冒充新的YOLO检测帧；方向不能由预测补造。

旧基线OpenCV DNN使用CPU，示例为416输入、2线程、活动6Hz/静止1Hz，都是配置而非真机FPS。旧“弱框/纯运动/待审类别只留候选”的发布门槛与本轮新目标冲突，须重构，不是直接翻一个publish_motion_only开关。撤回强帧、运动阈值和配置校验已有#66候选，B先核对避免重复开发；其历史175项报告不等于本轮独立验收。

<a name="agents"></a>

## 4. ①②完整目标图及策略

### 4.1 ①：明确内容、未知和食品清单分流

```mermaid
flowchart TD
    E[原事件及一张裁图] --> V[输入与图片校验]
    V -->|有效| M[视觉模型调用一次]
    V -->|无效| F[failed及脱敏错误]
    M -->|超时或结构错误| F
    M --> J[校验观察、证据及结果绑定]
    J --> KIND{观察结论}
    KIND -->|明确非食品| N[保存判断依据并自动归档]
    KIND -->|看不清或身份不确定| U[候选、证据缺口与补拍建议]
    U --> H[主流程等待用户明确补充]
    H -->|人工选择或填写| L[食品清单草稿]
    H -->|明确要求再识图| NEW[校验原事件版本与新请求]
    NEW --> V
    KIND -->|食品| L
    L --> MULTI{多项或有背景歧义}
    MULTI -->|是| CONFIRM[用户确认本次食品清单]
    MULTI -->|否| A[按业务条件进入②]
    CONFIRM --> A
    A --> EACH[逐项分析并保存各项进度]
```

| 组 | B须实现并逐分支自审 | A侧依赖 |
| --- | --- | --- |
| V01 输入/模型/绑定 | 校验图片与事件绑定、一次Provider、正常/坏图/超时/结构失败独立出口。 | 可信媒体、原事件/推理身份和worker装配。 |
| V02 明确非食品 | 明确内容判断及可见依据；只有本次相关目标全部非食品，且没有食品或未解决项才可请求归档。旧空输出、独立fixture标注、文件名不能当运行时判断。 | 原子归档、事件/任务终态/回执/W05一致及用户显式纠正，无库存副作用。 |
| V03 不确定与补充 | 保留未知候选、缺口、补拍建议；消费显式补充。混合食品/未知不能吞未知；重新识图必须用户明确操作并绑定新版本。 | 原事件补充/补拍入口、当前版本和授权校验。 |
| V04 清单与逐项适配 | 清单确认前②0次。消费可信固定观察与确认回执，按原food_index生成稳定项映射和逐项②输入；排背景或重排不串项。 | 不可变观察保存/读取、清单确认事务、稳定项ID和持久调度。 |

清单确认只决定“本次有哪些食品”，不自动确认重量、开封/烹调历史、库存批次或方向。明确非食品归档与最后库存确认由A确定性事务实现；B完成图中自身判断/适配，不能把A的数据库事务复制到①。

### 4.2 ②：内部分析循环，外部持久挂起与恢复

```mermaid
flowchart TD
    S[当前食品项、确认事实与资料视图] --> VALIDATE[校验作用域、版本与证据]
    VALIDATE --> READ[查询适用资料并保留独立保存判断]
    READ --> CALC[确定性营养计算与保存规则]
    CALC --> GAP{用户可回答的关键问题}
    GAP -->|无| RAG[按需原文解释并核验引用]
    RAG --> RESULT[结果及剩余未知]
    GAP -->|有| ASK[②选择一个关键问题和选项]
    ASK --> WAIT[主编排持久挂起事件、项与回合]
    WAIT -->|补答| CHECK[主编排核当前回合并重读可信状态]
    CHECK --> APPLY[②核回答证据并更新本项事实]
    APPLY --> VALIDATE
    WAIT -->|不知道或暂不补充| PARTIAL[标记本轮跳过并保留部分结果]
    PARTIAL --> DONE[partial结束，无活动等待点]
    READ -->|资料服务失败| ERROR[独立错误，不伪装缺项]
    CALC -->|无效数值或资料| ERROR
    CHECK -->|旧版本或旧回合| REJECT[拒绝过期回答并展示当前进度]
```

| 组 | 策略及正式模块要求 |
| --- | --- |
| A01 校验/查询/计算 | 复用旧确定性核心和冻结视图。用户事实缺失、候选待选择、资料无覆盖、服务故障、能力未接必须分开；只有前两类生成用户问题。 |
| A02 问题选择 | ②内部会话子图用确定性缺项表，按当前用途每轮一个关键问题。先处理身份、生熟等资料适用性；重量影响份量，保存历史影响相应判断，不无限追问答不出的字段。 |
| A03 补答消费/重算 | 状态包含事件/稳定食品项、事实和来源、输入版本、当前回合、已问/跳过项、结果版本。只消费本项当前问题，重复请求重放，异内容或旧回合拒绝；补答仅重算②，保留其他项。 |
| A04 结束/错误 | 进度至少complete、partial、waiting_user、failed。waiting_user必须有活动问题；partial保持未知且没有活动等待点，不能因底层AnalysisResult.needs_input再挂起，也不能改成ready掩盖缺项。 |
| A05 资料与调用预算 | 同视图、查询和有效授权未变可复用已核验资料；事实、策略或资料有效性改变才失效。每个受理回合最多一轮必要查询/计算/可选解释；同请求重放不增加Provider/检索调用。 |
| A06 规则与RAG | 未知可以只展示每100克参考而没有份量结果；已知不利保存事实不能因跳过/RAG/资料故障消失。用户显式纠正事实后按新版本重新判断并保留审计，不能永远锁死旧结论。 |

主编排由A新增带类型的食品分析开始/补答分发、持久回执、checkpoint序列化和恢复绑定；不复用③的conditions临时承载②会话，也不沿用清空所有食品项结果的恢复路径。B提供状态、端口和失败样例，可用受控替身完成模块回归，但不能因此宣称持久恢复通过。

分析partial结束与库存待确认独立。现有W06仅单项、数量非空且一次封结事件；多项最终确认须A新增一次批量事务，核清单/项/批次/库存版本，同批次多项先合计，任一失败整批回滚。不能逐项循环调用旧W06。

<a name="android"></a>

## 5. Android App、事件核心与模型方案

```mermaid
flowchart TD
    UI[运行页：开始、停止、模型、门区和状态] --> CAM[相机前台服务直接采集]
    CAM --> BUF[单调时间戳与有界帧缓冲]
    BUF --> LIGHT[轻量运动与跨帧位置证据]
    BUF --> SCHED[活动、温度和耗时预算调度]
    SCHED --> DET[公开模型与可替换推理后端]
    DET --> PERSON[人体排除证据]
    DET --> OBJECT[忽略类别名的物体框]
    LIGHT --> UNKNOWN[类别外物体候选]
    PERSON --> ASSOC[物体关联与证据融合]
    OBJECT --> ASSOC
    UNKNOWN --> ASSOC
    ASSOC --> ZONE[连续跨区、撤回与断档判定]
    ZONE -->|未成事件| BUFFERED[暂存候选和原因，限额回收]
    ZONE -->|有效物体事件| ID[稳定事件身份与去重]
    ID --> CROP[本次原帧选优裁一张图]
    CROP --> DB[持久事件与上传队列]
    DB --> W04[同事件ID幂等上传，再由①判断内容]
    BUF -. 测试模式 .-> VIDEO[完整原视频]
    DB --> EXPORT[导出会话清单、结果和日志]
    VIDEO --> EXPORT
    EXPORT --> WEB[Windows对照、标注和报告]
```

| 组 | B开发与A验收关口 |
| --- | --- |
| E01 相机/服务/内存 | Kotlin原生，优先CameraX；用户从可见界面授权并启动相机前台服务。页面退出不能意外停止服务；明确停止后释放资源。ImageProxy在finally关闭，异步核心只能使用自有内存/有效引用，不读已回收buffer。 |
| E02 调度/推理 | 轻量位置证据与重推理解耦、有界队列、丢帧/间隔计数和显式降载。优先复用YUV/灰度与必要RGB，只为持久裁图编码，避免照搬逐帧JPEG/多次解码。CPU必须可用，GPU/NPU实际执行或回退分别记录。 |
| E03 非人体物体 | 类别名只作检测证据，不作食品筛选；运动补类别外物体。大人物框覆盖手持物不能全部抹掉；空手/肢体、空袋/工具、食品、多物体一起验证。 |
| E04 关联/三区 | 跟踪ID不等事件ID；处理遮挡/ID切换但不强拼不同物体。完整outside→gate→inside为入，反向为出；门区首次出现、跳区、长断档和返回起点不确认。撤回清本轮材料，完整反向动作建新事件。 |
| E05 选帧/持久上传 | 选帧须属于本次有效穿越且原帧仍在，不能借旧强帧或拼其他帧几何。包校验后原子发布，事件/队列可恢复；有效持久ACK前保留原事件身份。认证失败暂停、可重传失败退避，容量耗尽显式降级并计损失。 |
| E06 录像/同步/导出 | 测试完整录像与框/轨迹等sidecar分开；记录Finalize/error、视频完整性、实际分析间隔。保存buffer尺寸、cropRect、旋转/镜像、传感器/模型/录像坐标变换版本；单调时钟到录像PTS及分段起点映射，缺失时不得猜同步。 |
| E07 共同核心/交付 | Android与Windows复用同一事件规则核心和可运行命令，避免两份近似算法。交APK、源码、可复现构建/安装/回退、模型来源与摘要、依赖、配置、导出说明和离线回归。A执行真实相机/功耗/温控/效果验收。 |

先做目标机M0：分析+录像、无可见预览的后台/锁屏分析、旋转/相机中断恢复。CameraX用例组合须实测；服务存活或录像可播放均不证明分析连续。被系统强制停止后不能宣称能自动重开相机。旧8小时门槛已改为纯电池完整3小时；A分别验日常和录像模式。

模型改进使用既有调研候选：YOLOv8n为旧基线/回退；YOLO26n为优先公开候选，YOLO11n为兼容备选。具体默认由同视频、同真值及目标机结果选择，不因版本新就替换。权重输入尺寸、类别表、输出头/布局、精度、解析器、资产SHA和推理后端必须登记；换ONNX文件不代表旧解析器兼容。

骁龙8+ Gen 1具备Kryo CPU、Adreno GPU及Hexagon能力，不能把峰值TOPS或桌面GFLOPs换算成手机持续FPS。优先评估CPU及ncnn Vulkan GPU，QNN/NPU做兼容性对照且不阻塞CPU交付。允许公开权重格式转换/必要量化校准，不开展定制训练。旧416/6Hz只是基线起点；不承诺零漏报或无条件满足所有非人体物体检测。

核对依据：[高通规格](https://www.qualcomm.com/content/dam/qcomm-martech/dm-assets/documents/Snapdragon-8-plus-Gen-1-Product-Brief.pdf)、[YOLO26官方文档](https://docs.ultralytics.com/models/yolo26/)、[ncnn构建](https://github.com/Tencent/ncnn/wiki/how-to-build)、[QNN执行器](https://onnxruntime.ai/docs/execution-providers/QNN-ExecutionProvider.html)、[CameraX分析](https://developer.android.com/media/camera/camerax/analyze)、[录像](https://developer.android.com/media/camera/camerax/video-capture)、[坐标转换](https://developer.android.com/media/camera/camerax/transform-output)、[前台服务类型](https://developer.android.com/develop/background-work/services/fgs/service-types)。这些是调研依据，不是本项目真机成绩。

<a name="windows"></a>

## 6. Windows本地网页测试工具

工具由B开发网页与本地服务，A使用并人工评测。不塞进生产FastAPI，不接数据库，不在浏览器放云凭据，不另写①②/库存业务逻辑。

| 操作 | 交付要求 |
| --- | --- |
| 会话与导入 | 记录现场/重跑来源、视频SHA、代码/模型/配置摘要、设备环境与时间基准。校验视频、事件、裁图、source/sidecar和日志；缺项列出，不能按文件名猜配或用电脑结果补手机证据。 |
| 电脑重跑 | 同一视频按媒体时间顺序交共同事件核心；新run_id不覆盖原结果，进度/取消/失败可见。旧Python重跑仅作历史基线；推理精度/后端差异单列。 |
| 回放 | 播放/暂停、逐帧、按事件跳转；叠加检测/运动/光流、框/分数、轨迹、门区、正式事件、候选原因及裁图。未记录标未记录，光流不冒充YOLO检测。 |
| A标注 | 原视频独立标全部动作，没预测也可标漏报；保存动作ID、时段/框、方向、内容/负例、备注及版本，关闭再开可续存。模型预测不能自动成为真值。 |
| 匹配与导出 | 一个动作至多一个正式命中，多余计重复；候选仅保留不计正式上报。支持修正对应关系并追溯原因；导出可重新导入JSON、逐动作/阶段CSV及可读报告，包含全部失败与未验证项。 |
| 两个模型切换区 | 边缘区：公开模型/尺寸/精度/后端/跟踪配置；①区：A后端登记的模型配置。同视频或同裁图对照，固定真值、提示词、Schema和评分规则，各次独立记录，不改生产默认。 |
| 完整链路 | A明确发起测试，走A现有W04→worker→①②→W05/任务查询；重跑不自动触发云调用。展示真实结果、按条件跳过原因、缺项/错误/依赖，不能用fixture伪造成功。 |

W04设备Bearer与W05用户会话不是同一种权限。工具不能拿设备令牌冒充用户读取权限，也不能直接取worker内部vision_result/analysis_result；完整脱敏①②结果读取/导出由A提供。旧W05修复部署前不能假设已有state/task_id/task_state/error；部署后补拍建议从questions[*].field=`items.N.reshoot_hint`读取，N是原①项下标，不是过滤后的显示位置。

默认测试止于识别、分析和查询；工具不自动W06确认或增减库存。后端轮询超时继续查原任务，不能换事件ID重提初始识图。经当前本地worker走通也不代表AgentArts高代码已接线；A装配后另记环境和证据。

三层真值分别统计：①边缘全部非人体物体取放；②视觉食品/明确非食品/不确定；③业务确认与库存。空袋/空杯/工具正确送①在边缘层算命中，不能因云端非食品改记误报。至少分列正式命中、仅候选、完全漏报、重复、误报、方向错误和裁图覆盖。无独立真值不报召回率，不用综合分掩盖单项退化。真机基线建立前不虚构绝对准确率门槛。

<a name="acceptance"></a>

## 7. A/B契约依赖、后端验收与发布

### 7.1 必须冻结的语义

| 对象 | 必须绑定及核对 |
| --- | --- |
| 不可变①观察 | 可信observation_ref、版本、完整输出摘要和格式/算法版本；不能由调用方自行声明可信引用，不静默取latest。 |
| 摘要内容 | Schema校验后的完整①输出包：R01、内部判断/证据、名称映射与策略版本。复用确定性JSON与SHA256（键排序、UTF-8、紧凑分隔、拒非有限数）；图片SHA、R01摘要、完整包摘要不能互相代替。 |
| 清单确认 | 原event_id/预期版本、推理ID、观察引用/版本/摘要、清单版本及确认操作身份。原food_index不因过滤重编号，确认后分配稳定food_item_id；重复/越界/错引用/错摘要拒绝。 |
| ②会话/补答 | 会话、稳定项、事实/分析输入版本、当前等待回合/字段、来源、新request_id和幂等键。相同请求重放，异内容或旧回合拒绝。 |
| 发布/归档 | 当前事实、策略/资料版本与仍有效授权；归档判断/原因、事件/任务/回执/W05原子一致；纠正生成新版本，迟到结果不得覆盖。 |

字段名为待公共契约PR冻结的语义，不代表旧DTO/HTTP已接受。A负责权威状态、事务和持久身份；B回交正式端口、状态模型与失败样例。契约未齐时可依赖注入做模块回归，阻塞项须给字段、输入输出及调用位置，不以缺后端为由只交演示。

### 7.2 确定性后端验收矩阵

| 编号 | 分支 | 必须核对 |
| --- | --- | --- |
| N01 | 钥匙旧空结果及同图番茄空结果 | 都是缺食品证据/待补充，②0、归档0；不能读fixture标注作归档判断。 |
| N02 | 新明确非食品及有效证据 | 正常归档、②0；任务/W05/原因一致。food_lots记录/数量/版本、inventory_adjustments、家庭inventory_version均无变化。 |
| N03 | 非食品同时携食品/未知，或事件/推理/证据矛盾 | 拒绝归档，不吞未知/食品，不写库存。 |
| N04 | 不透明包装、无食品证据、超时、坏JSON/坏图 | 不确定与失败走不同展示路径，不能归档非食品。 |
| N05 | 重复归档、回执丢失、事务异常 | 同操作重放、异内容拒绝、异常全回滚，无部分终态。 |
| N06 | 归档后纠正及旧推理迟到 | 显式新版本、保留历史，旧结果不覆盖，不自动再识图。 |
| L01 | 多食品尚未确认 | ②0，不登记可执行分析任务，保留原观察。 |
| L02 | 合法确认两项 | 两个稳定项/任务，各一次②；保存各自结果、缺项、来源及原观察绑定。 |
| L03 | 只选一项/排背景/提交重排 | 只分析正确源项，被排项0，不按过滤后位置串项。 |
| L04 | 错引用/事件/推理/版本/摘要，重复或越界索引 | 确认失败且新任务/②0；不能凭同名放行。 |
| L05 | 同确认重传、同键异清单 | 同内容复用回执/任务，不增加调用；异内容冲突且不部分登记。 |
| L06 | 一项成功，另一项未知/失败，用户跳过 | 成功结果保留；partial没有活动问题，错误与未知分开，不为库存确认无限补问。 |
| L07 | 重启/中断/回执丢失/旧项补答 | 恢复当前项及输入版本，不重跑①/完成项，不消费旧回合。 |
| I01 | 最终多项库存确认及同批次合计、单项冲突 | A单次批量事务核版本和合计，任一失败整批回滚，幂等重放；不循环旧W06。 |
| W01 | #71四组成功/不确定/坏图/模型超时 | 正常/真正待补拍与failed分开；坏图Provider0次、超时1次；同事件回传任务状态/错误码及W05脱敏结果。 |

先固定响应/故障注入，再真实HTTP与专用隔离PostgreSQL，最后真实模型，各层分别报告。以上新分支仍是验收条件，不能因表格存在填“通过”。多项登记与回执同事务，实际②在事务外执行；初版按项串行即可，不要求无依据的并发。

回传同一事件的代码/契约/环境版本、观察引用/版本/摘要、事件/确认版本、稳定项与源索引、每项输入版本/状态/结果/缺项、实际调用次数、归档原因、任务错误与W05，以及库存前后记录/流水/版本差异。标清替身或真实库，不含凭据、签名链接或Provider原始诊断。

②到④的剩菜交接另外核对当前批次/库存/输入/策略版本和证据来源。历史保存判断不自动成为当前批次适用证明，也不替代④对具体候选工序、器具、份量与状态的独立制作核验；A负责可信组装/接线，B提供版本化②判断，C核消费策略。#75的具体审阅和失败分支另行留证，不以本文件整理视为已修复或通过。

### 7.3 原生与发布关口

- 固定同批独立真机视频和真值，对比旧基线与候选；边缘核心/模型更换分组对照，历史156/224等食品口径不能直接当新“全部物体”分母。
- A执行纯电池完整3小时、后台/锁屏、分析+录像、相机/网络/进程中断、温控降载与恢复；记录设备/系统/APK/模型、实际采集/分析间隔、丢帧/缺口、电量和温度。电脑性能不替代手机证据。
- 认证失败、存储不足、队列满和后台停止必须可见；未ACK证据不能被普通缓存清理静默删除。在途轨迹重启后不能伪装连续观测。
- A先部署兼容新契约的服务端，再启用依赖新语义的App/工具。APK/模型可回退，数据库版本与事件身份不回退复用；旧待发送事件由兼容服务处理。

<a name="delivery"></a>

## 8. B自审、程序PR与整套完成标准

①、②、App分项PR同时推进，Windows工具配套PR；共同协议/核心先明确归属和依赖，不各写一套。合理拆函数或复用核心可以，但须逐节点/分支对应，不能修改图隐藏未实现项。

每份程序PR填以下表，并为本文件V01–V04、A01–A06、E01–E07组内每一个节点和出口展开行，不能只整组打勾：

| 图版本及节点/分支 | 正式源码/函数/可运行入口 | 测试命令与预期 | 实际结果/证据/SHA | 完成层级及A依赖 | 自审发现与修复 |
| --- | --- | --- | --- | --- | --- |
| 按实际填写 | 必须被正式包或App入口调用，不只存在examples | 正常/异常/未知/恢复分别列 | 未运行写未运行，记录外部调用计数和身份/版本 | 模块实现、离线通过、待A接线、真实验收分列 | 问题、修复SHA、回归结果；未修复列负责人和风险 |

B自审是作者质量检查，不冒充独立复核；正式PR仍需非作者审阅，仅A合并。代码合并、云端发布、后端联验、真机验收分开记录。不得把xfailed/skipped计为passed，不重复累加重叠套件，也不能把真实调用的固定替身记成真实模型。

完成顺序是依赖关系，不要求串行先做App再改①②：A/B冻结契约与端口；B并行推进①②完整模块及原生/共同核心；提供Windows工具；A接线并执行确定性后端与真机测试；B据失败材料修复，同样本回归。没有真实环境时交出可复现模块/构建与阻塞清单，不虚构验收。

整套完成需：图中所有职责都有正式实现及证据，①②分项自审齐全、APK/工具可运行，A侧新业务分支和真机验收完成。只完成#70/#73/#75之类样例不能宣布本轮完成。本轮没有新增产品选择需要A重复拍板；工程字段在契约PR审查。

<a name="evidence"></a>

## 9. 历史证据与复现入口

单文件可直接接手；下列固定Git链接用于追溯，不要求B先翻旧文才能获知开发要求。所有历史结论只对其版本和范围有效。

| 材料 | 固定证据及边界 |
| --- | --- |
| 整理前完整内容 | [8a02898完整快照](https://github.com/lMakiNishikinol/AgentFridge/tree/8a0289873585527d60a9d45df74b6af28e71b3d2)，含W05代码、32项文件摘要及旧交接。不是最新main。 |
| ①②完整源码调研 | [节点/loop/策略全文](https://github.com/lMakiNishikinol/AgentFridge/blob/8a0289873585527d60a9d45df74b6af28e71b3d2/docs/调研/智能体1_2结构与节点策略调研_20261202.md)。 |
| YOLO源码调研 | [循环/状态机/参数/风险全文](https://github.com/lMakiNishikinol/AgentFridge/blob/8a0289873585527d60a9d45df74b6af28e71b3d2/docs/调研/YOLO边缘程序循环与策略调研_20261202.md)。 |
| #71及W05 | [原答复](https://github.com/lMakiNishikinol/AgentFridge/blob/8a0289873585527d60a9d45df74b6af28e71b3d2/docs/协作/B交接_20261202/PR71审阅与W05问题答复_20261202.md)、[同事件脱敏证据](https://github.com/lMakiNishikinol/AgentFridge/blob/8a0289873585527d60a9d45df74b6af28e71b3d2/docs/协作/B交接_20261202/evidence/W05单图联验_20261202.json)。445 passed/4 skipped/91 deselected及组合专项13属旧范围，和其他专项有重叠，不累加。 |
| #73 | [PR](https://github.com/lMakiNishikinol/AgentFridge/pull/73)、[3cc8b69复跑说明](https://github.com/lMakiNishikinol/AgentFridge/blob/3cc8b69a428f0db65e91fcc851116d181aa236a4/apps/agents/examples/vision_category_handoff/README.md)、[独立证据](https://github.com/lMakiNishikinol/AgentFridge/blob/8a0289873585527d60a9d45df74b6af28e71b3d2/docs/协作/B交接_20261202/evidence/PR73独立复验_20261203.json)。固定响应+②替身，只到确认前拦截。 |
| #70 | [PR](https://github.com/lMakiNishikinol/AgentFridge/pull/70)、[2a7dc065说明](https://github.com/lMakiNishikinol/AgentFridge/blob/2a7dc065bc60848a09e571d54d75afba935eca33/apps/agents/examples/food_analysis_joint/README.md)、[独立复跑摘要](https://github.com/lMakiNishikinol/AgentFridge/blob/8a0289873585527d60a9d45df74b6af28e71b3d2/docs/协作/B交接_20261202/evidence/PR70进度复跑_20261203.json)。五组+两种单轮补答完整JSON匹配，不是pytest七项。 |
| #75与旧边缘候选 | [#75](https://github.com/lMakiNishikinol/AgentFridge/pull/75)已按bb8b061独立复跑8 passed、1 xfailed，当前入口与责任见[第11节](#leftover-evidence)；[#66](https://github.com/lMakiNishikinol/AgentFridge/pull/66)旧修复候选，缺历史录像复验，不算B原生交付。 |

本单文件分支按A明确要求不携带AOCI或代码资产；原治理资产在备份保留，不声明本分支正式索引已对齐。B的功能分支仍遵循最新main的AGENTS/契约与维护要求。

<a name="prompt"></a>

## 10. 给B的执行提示词

你负责本轮①图像识别、②食品分析、Android原生边缘App及Windows本地评测工具开发。请完整阅读本文件，以其中已确认决策、三张目标图、节点策略和验收矩阵为实现要求。旧版核心、#70/#73/#75的离线样例可以复用，但不能替代正式模块；不要继续仅交演示来表示程序更新完成。

本handoff分支只有这一份说明，不是代码基线，不要合入main或从此建立功能分支。请从A指定的最新main分别建立①、②、App程序分支/PR，同时推进；Windows工具可独立配套PR。开工回传基线SHA、各模块入口、按图缺口和接口依赖，再持续交付正式代码；不要等待所有任务完成才首次回传。

①必须区分明确非食品/缺少食品证据/不确定/失败；自动归档依赖明确判断和证据，空foods、样例真值和文件名不能代替判断。多食品在用户确认本次清单前②调用0次，确认后绑定固定观察引用/版本/完整摘要及稳定项，逐项分析和保存结果，不自动写库存或再识图。

②必须实现内部问题选择、补答消费、重算和结束子图，每轮一个关键问题，允许不知道/暂不补充后partial结束。保留未知和独立不利判断；待补充、资料无覆盖、服务故障分开。补答只处理当前项/回合/版本，不重跑①、不丢其他项结果。主编排持久恢复、公共契约、业务事务由A接线，提供明确端口和可复现阻塞材料。

App必须直接使用手机摄像头，交可安装APK和可复现构建。边缘只判断有效非人体物体取放，所有这类事件送①，不按食品类别拦截；覆盖跟踪ID变化、撤回、遮挡、完整往返、单图选帧、持久队列及幂等。仅公开模型，不训练；CPU可用，真实GPU/NPU及回退留证。测试完整录像、日常裁图/事件/日志；A执行纯电池完整3小时和后台/锁屏等真机验收，你负责程序、步骤和修复。

Windows网页支持现场导入、同核心离线重跑、逐帧对照、人工标注续存、两个模型切换区、JSON/CSV/报告导出及经A后端的①②完整链路；手机/电脑结果分开，缺能力显示依赖，不能伪造成功或自动改库存。

每份程序PR附本文件第8节自审表，展开每个图中节点和正常/异常/未知/恢复分支，绑定正式源码、可运行入口、测试命令、实际结果和SHA；列自审问题、修复与未完成依赖。作者自审、非作者审阅、A的真实联验分别记录，不把替身/样例/跳过算正式通过。最终以整套图实现及A验收为完成标准。需要技术字段时提交具体契约差异与样例，不重复询问本文件已拍板的产品选择。


<a name="leftover-evidence"></a>

## 11. PR75剩菜证据入口与B最新进度

> 2026-12-03 更新。状态：源码审查及离线复跑完成，后端证据组装待接线。范围：B程序/App进度、②到④剩菜证据、跨批次反例与A/B/C分工。源码依据：当前main的387b461637e4c8b6fac8a08109ae5c427555adbe、PR75的bb8b0613c8b728b0a8314f795a807282ec1b861c；交接包承接8a02898，未因此整合C的新源码或合并#75。

### B 恢复后的可见进度

| 范围 | 本轮新增证据 | 结论 |
| --- | --- | --- |
| ①②程序 | B新增[Draft PR75](https://github.com/lMakiNishikinol/AgentFridge/pull/75)，只有一份测试和一份说明，调用既有②保存判断与C的④门禁。#70/#73的可见SHA仍为2a7dc065/3cc8b69。 | 有继续做跨模块离线复验；尚无按目标图完整更新①②的新增正式模块PR。 |
| Android App及共同核心 | 当前main与#75检出未找到AndroidManifest、Gradle/Kotlin工程或APK；本轮PR列表也没有新的App程序PR。 | 尚无可核对的App跟进交付，不能据此认定B本机没有未公开工作。下一次须回传分支/SHA、工程入口、构建命令及APK，而非仅口头状态。 |
| Windows评测工具 | 本轮没有新的可运行网页/回放标注工具交付证据。 | 仍按[按图交付要求](#delivery)推进，不因#75通过而勾选完成。 |

当前分工和目标未变：①②完整按图更新、自审，同时推进App；三份主程序PR分别审阅，工具可配套PR，最终整套验收。#75的②→④测试是新增接线材料，不替代上述程序交付。

### 谁组装：已有入口与待接线入口

**当前没有已实现的“②剩菜证据→④本轮可信输入”后端组装入口。** A应在T01 `fridge_context` 的可信后端读取/适配层完成组装与重新核验，然后经可信适配向④注入图内 `conditions.c_planning.leftover_evidence`。这是接线位置安排，不是新增HTTP路由已存在的声明。不能让用户请求、生成模型或B的fixture自行填写可信绑定。

| 现有入口 | 能做什么 | 不能据此推断 |
| --- | --- | --- |
| [inventory.repository.read_inventory](https://github.com/lMakiNishikinol/AgentFridge/blob/bb8b0613c8b728b0a8314f795a807282ec1b861c/apps/backend/app/inventory/repository.py) → [service.list_inventory/lot_data](https://github.com/lMakiNishikinol/AgentFridge/blob/bb8b0613c8b728b0a8314f795a807282ec1b861c/apps/backend/app/inventory/service.py) | 同一Session读取家庭inventory_version和库存行，Web结果带批次version、数量/单位、保存/烹调时间。默认连接为REPEATABLE READ。 | Web分页结果不是已经冻结的T01全量上下文；跨页/跨请求不能直接拼接成同一次库存读取。 |
| [analysis_data.service.read_analysis_snapshot](https://github.com/lMakiNishikinol/AgentFridge/blob/bb8b0613c8b728b0a8314f795a807282ec1b861c/apps/backend/app/analysis_data/service.py) | 需read_authority，调用授权网关，核对结果身份、请求/载荷摘要及分析尝试/视图关联；返回历史快照。 | 返回currentness_checked=false；不是当前批次适用证书。默认UnavailableAuthority拒绝授权，真实网关仍需A注入。 |
| 同服务的get_data_view / publish_analysis_result | 已有资料视图有效性、来源撤回/替代、发布授权及发布时适用性检查。 | 发布时通过不代表④使用时仍有效；它们不是批次血缘、当前库存或候选制作核验的完整检查器。 |
| [工厂make_read_context](https://github.com/lMakiNishikinol/AgentFridge/blob/387b461637e4c8b6fac8a08109ae5c427555adbe/apps/agents/src/fridge_agents/deploy/factory.py#L91) → ToolExecutor.read_context | 已有客户端经MCP调用fridge_context并解码ContextResult。 | 客户端存在不证明后端工具执行端已实现。当前[BusinessToolPort](https://github.com/lMakiNishikinol/AgentFridge/blob/bb8b0613c8b728b0a8314f795a807282ec1b861c/apps/backend/app/integration/ports.py)仍为预留/禁用执行端，[application](https://github.com/lMakiNishikinol/AgentFridge/blob/bb8b0613c8b728b0a8314f795a807282ec1b861c/apps/backend/app/application.py)没有注册analysis_data或新组装路由。 |

### 字段 → 现有记录或入口 → 当前状态 → 负责人

下列“待补”是代码与契约缺口，不要求B凭空制造数据。A拥有业务权威与持久映射，B拥有②判断/事实校验，C拥有④消费门禁及候选核验策略。

| 字段 | 现有记录或入口 | 当前状态与需要接线的内容 | 负责人 |
| --- | --- | --- | --- |
| lot_id、批次版本 | FoodLot.id/version；read_inventory、lot_data | 可读取；须从同一库存快照核对。当前公共ContextLot没有批次version字段，LeftoverEvidence也没有lot_version；A需冻结可追溯版本表达，不能只靠名字或food_index找批次。 | A提供快照/契约/映射；C核对消费。 |
| inventory_version、当前quantity/unit | Household.inventory_version；FoodLot.quantity/unit；InventoryData | 可读取；同一次读取冻结后生成④上下文。改数量、单位或放回原批次会更新版本，旧证据不可直接重绑为新事实。 | A。 |
| ②观察项与输入版本 | analysis_observations；analysis_item_confirmations；AnalysisBinding中的event/observation版本、摘要、food_index、input_version | 分析侧绑定已有结构；尚无稳定的lot_id↔观察食品项/确认版本映射。新批次或原批次回放必须由业务确认事务登记关联，不能用数组位置或同名推断。 | A持久映射；B保留并核验分析绑定。 |
| result_ref、结果摘要及当前指针 | analysis_results.snapshot/payload_digest；analysis_current_publications按家庭/用户/事件/food_index定位 | 历史结果和事件项当前指针已有记录结构，但不是按lot_id定位。W06的job.result_ref为设备事件记录ID，不能当②的ares结果引用。待A把批次映射到正确②结果及输入/事实版本。 | A；B回传结果出处；C拒绝错源。 |
| ④本轮context_id/input_version与lot_hash | ContextResult；[LeftoverEvidence及门禁](https://github.com/lMakiNishikinol/AgentFridge/blob/387b461637e4c8b6fac8a08109ae5c427555adbe/apps/agents/src/fridge_agents/planning/meal_evidence.py#L16) | 门禁检查本轮context、规划input_version、inventory_version和digest(lot.model_dump(mode="json"))。这里input_version是④本轮版本，不是原②输入版本；须分别保存对应关系。lot_hash不是原始SQL行摘要，也不包含当前DTO未表达的批次版本/历史。reference_id只是ID，尚无明确的后端result_ref映射。 | A组装/冻结投影与摘要；C核验；B提供原分析版本。 |
| 首次保存时间storage_started_at | FoodLot.stored_at；②冻结输入stored_at及其事实证据 | 同原批次放回保留stored_at；新批次stored_at为新建时刻。仅有当前行不能证明全血缘首次保存时间；须查已确认原始历史，不能拿新stored_at覆盖旧起点。 | A保存/读取来源及历史；B校验②输入。 |
| 原烹调时间cooked_at | FoodLot.cooked_at；FrozenInput.raw_input/effective_input及LeftoverHistory.cooked_at | 可以有精确时间或未知；新批次未自动继承。现有Web cooked_on修正会清空cooked_at，只有日期不能伪造精确时刻。复热不重置原烹调时间。 | A维护证据/精度；B按未知或真实时间判断。 |
| 已确认components | ①内部visible_ingredients；分析字段事实/确认记录可承载带来源事实；recipe_history.ingredients保存菜谱快照 | 无当前批次权威成分集合及关联入口。可见原料不是完整成分，菜谱接受/快照不是实际烹调证明；必须关联实际制作及用户确认，或保留成分缺项。不能据“未见”声称不含限制成分。 | A来源与确认持久化；B保留事实来源；C限制筛查。 |
| 复热/新批次关联原批次 | W06 resolution含所选lot_id；InventoryAdjustment记录前后数量/单位和原因 | 同批次可追踪数量变化；当前没有复热/拆分/合并/新批次的可信父子血缘记录，也没有完整保存史累积入口。不能凭名称或最近一条记录继承；来源不明保留缺项并请求确认。 | A业务记录/事务；B消费历史；C不擅自补齐。 |
| 当前读权限与原结果身份 | read_analysis_snapshot(read_authority=...)、AuthorityGateway.verify | 内部检查钩子已有，默认拒绝；A注入真实身份与授权。通过快照读取只证明允许读及内容绑定，不证明当前可用于本轮规划。 | A。 |
| 当前批次/事实版本及②策略版本 | 库存版本、分析输入/确认版本、LeftoverAdvice.policy_version=household-leftovers-2；资料来源版本与状态 | 历史快照未做完整当前性重验。LeftoverEvidence未携带②policy_version；现有计算/舍入Policies不能充当剩菜策略版本。A需向B核对策略及事实变化，必要时重新调用②，再生成本轮证据。 | A重验/调度与契约；B版本化②判断；C消费校验。 |
| assessed_at | ②输入as_of；analysis_results.created_at；④LeftoverEvidence.assessed_at | 现有②LeftoverAdvice无assessed_at字段。as_of、存库时间和本轮复核时间意义不同；A记录基于哪份事实/策略在何时重新评估，不能复制created_at冒充实时复核。 | A封装可信复核证据；B提供计算时点与策略。 |
| valid_until | 资料视图/来源/授权期限；②recommended_use_by窗口；④LeftoverEvidence.valid_until | 有各自期限，尚无④本轮证据有效期计算器。②建议使用窗口不是自动授予证据TTL。A按当前授权、来源有效性、事实新鲜度及适用策略上界保守取限；无法证明则不给有效凭证，不照搬fixture的NOW+1h。 | A制定/执行证据期限；B说明②窗口边界；C核对区间。 |
| decision/missing_fields、conditional_storage | assess_leftovers、LeftoverAdvice；④leftover_issues | ②判断与缺项可用，但必须先验批次归属与当前绑定，再读结论。conditional_storage只给条件化保存依据，不能代表复热/改造许可。 | B输出；C先验归属再消费；A供可信绑定。 |
| 具体候选的工序/器具/份量/剩菜状态 | MealExtensionPlanner.preparation_port → PreparationCheck(candidate_hash/context_hash/input_version/时间) | 已有独立候选核验端口和缺省阻断，#75正常组使用固定替身；真实核验实现与接线未验证。按候选及当前事实复核，不因保存判断通过而跳过。 | C实现候选核验策略与消费适配；A提供可信事实、装配和真实联验；B按需提供分析依据。 |

### 接线顺序与回归矩阵

1. A在T01可信读取/适配层取得同一库存快照及本轮授权；选定批次、数量/单位、版本、上下文和原观察项/结果/事实来源。跨批次或无法证明归属先阻断，再读取/应用②结论。
2. A调用既有历史快照读取并注入真实读权限，核对②原始事实、策略及来源是否仍适用；不把currentness_checked=false改名当作通过。资料、事实、批次或策略变化需刷新，不能只改context_id和lot_hash继续用旧判断。
3. A生成可追溯本轮证据和assessed_at/valid_until；公共Schema与图内LeftoverEvidence补齐版本/结果来源表达后交C消费。B提供版本化②结果及缺项语义；来源不足走补充，不伪造合格记录。
4. C按“绑定→时效→②结论/缺项→成分与模式→具体候选制作核验”执行；真正同批次的不利事实继续保留。A固定响应联验后再做真实HTTP/隔离PG和真实适用性联验，后者未执行保持未验证。

| 编号 | 接线回归 | 预期与责任 |
| --- | --- | --- |
| R75-01 | 其他批次do_not_store（#75原反例） | LEFTOVER_BINDING_INVALID，候选0，制作调用0；C修正门禁读取顺序，A接线回归。 |
| R75-02 | 其他批次conditional_storage或needs_input；错context/规划输入/库存版本/lot_hash | 全部先判绑定错误；不能出现放行、错误归因或错误补问。A/B/C各测生产/消费边界。 |
| R75-03 | 同批次do_not_store；保存史缺项；过期；缺候选制作核验 | 分别保留拒绝、待补充、过期和制作待核验路径，不能因顺序修正抹掉真正不利判断。C定向回归，A消费。 |
| R75-04 | 同批次放回/改数量单位；批次版本变更而ContextLot可见投影未变 | 旧映射和适用证据失效；不得仅靠lot_hash接受旧批次版本。A冻结契约和事务回归。 |
| R75-05 | 新批次无血缘、复热、日期精度降低、成分未确认 | 不重置原烹调/首次保存，不自动继承原批次；未知保持缺项。A事实/血缘回归，B重新判断。 |
| R75-06 | 撤权、来源撤回、②策略升级、旧result_ref或旧②输入版本 | 历史内容仍可按授权读取与当前可用性分开；无当前证书则阻断/重新评估。A/B。 |
| R75-07 | 同批次保存判断通过，但候选工序/器具/份量/状态不适用 | 制作核验拒绝或待补充；固定替身通过不算真实适用性通过。C策略，A联验。 |

### 独立复跑结论

已在隔离检出bb8b061运行#75测试，结果8 passed、1 xfailed，与B回报一致；跨批次do_not_store实际LEFTOVER_REJECTED，候选0、制作核验0。#75仅对此已知错误码条件标记xfail，修复后应得到9 passed，不能把xfailed计为通过或“无问题”。

本轮只核对入口、证据与接线安排，没有修改C门禁、合并#75、调用真实模型或数据库，也没有运行手机。后端R75矩阵已列为接线验收要求，尚未执行。复跑使用上述固定SHA的源码；本节记录九组结果和接线范围，不另附文件。
