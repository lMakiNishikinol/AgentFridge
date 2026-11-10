# A/B/C 开发交接与 MCP 接入说明

> 2026-11-06 更新。A 开发主智能体、多智能体协作图并规划单体编排。B/C 实现各自子图。B 负责①②，C 负责③④⑤。成员按[功能需求](../方案/智能体功能需求.md#agent-roles)自行安排，接口以[跨业务通信 v0.2](../接口规范/跨业务通信契约_v0.2.md)及共享包为准。

项目以 AgentArts 高代码运行 LangGraph，受限业务工具经公网 MCP 中转和本地 connector 执行。已有可用于开发的共享契约、离线样例和 MCP SDK 本地测试记录。真实云端、中转和本地执行链按环境逐项验证。

本批②食品分析和数据库专项按[实施答复与授权](食品分析/实施答复与授权.md)核对共同 SHA、开工范围及接口样例。食品分析 DTO 从 `fridge_bridge.analysis` 导入，见[共享包说明](../../packages/bridge-contracts/README.md#食品分析公共-dto)及[字段冻结补充](食品分析/字段冻结补充.md)。

## 1. 能否直接开始

| 工作 | 当前判断 | 从哪里开始／谁还需补齐 |
| --- | --- | --- |
| A 的主入口、状态与协作图 | 可以按契约和 fixture 开发 | 主图接 meal／health、独立 review 和终态，维护角色契约卡 |
| A 的 RAG 知识库 | 按④、②、③的顺序接入 | 资料范围和维护见[RAG 需求](../方案/智能体功能需求.md#rag-knowledge) |
| B 的识图观察、食品分析 | 可以按契约开始离线开发 | 从共享包导入 vision／runtime／business，运行本页开工检查 |
| C 的健康及菜谱草稿、独立复核、夜间批次 | 可以按契约开始离线开发 | health／profile_inference 以及 review／night fixture，相关模型权限由 C 实际核实 |
| 云端 Agent 工程与发布 | A/B/C 在 apps/agents 开发，B 负责发布 | A 交主图与入口映射，B/C 交各自子图和样例。实际运行时、镜像、依赖锁和 Trace 随发布留证 |
| 云端经 MCP 操作真实库存／提案 | 先使用 fixture，按实际就绪情况接线 | A 补业务 T 服务、持久执行回执、relay 迁移／配置和 connector。B 随发布记录共同协议版本与实际客户端调用 |
| 网页对话、设备识图与用户确认闭环 | 当前不能直接端到端验收 | W04—W06、W08、W10—W11 的执行链仍预留；不是访问文档 URL 就能得到成功 |

结论是“可开始共享契约及各自云端模块开发”，不能描述为“拉下代码就能跑真实全链路”。下列命令不需要数据库、手机、云账号、模型或公网 MCP。

## 2. 领取正确版本并独立复验

从最新 main 或负责人指定的任务分支获取完整仓库。新建复验副本可使用：

```powershell
git clone https://github.com/lMakiNishikinol/AgentFridge.git AgentFridge
cd AgentFridge
git rev-parse HEAD
```

已有工作副本先保留自己的未提交内容，Fetch 后核对 PR 的最新 head；遇到分叉或需要引入别的分支请 A 处理，不使用 reset --hard／强推替换个人工作。正式开发在 A 确认的任务分支进行；每项新任务按协作规则从最新 main 建分支。不要直接往他人的 PR 分支写代码。

前置工具：Git、Python **3.12**、uv。共享包的 Python 范围是 >=3.12,<3.13；这不是宣称整个 AgentArts 云端兼容组合已冻结。在仓库根目录执行：

```powershell
uv venv --python 3.12 apps/agents/.venv
uv pip install --python apps/agents/.venv/Scripts/python.exe ./packages/bridge-contracts
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role B
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role C
```

Linux／容器开发机将解释器路径改为 `apps/agents/.venv/bin/python`。首次安装会获取 Pydantic 和构建依赖。安装完成后的检查离线运行。A 复验公共契约使用 `--role all`，B 和 C 使用上面的对应参数。

正常结果包含 `mode=offline_contract_check`、`contract_ready=true`、`cloud_e2e_ready=false`、`external_requests=0`。B 检查 R01／R02 和 planner 五工具；C 检查 R02／review／night 和共享七工具。它们是模拟包验证，没有执行真实工具或业务写入；C 可检查所有 Schema 不表示任意一份授权都能调用七工具。

不要只把 apps/agents 单独复制出去：检查脚本还需要 packages/bridge-contracts 下的 fixtures 和 Schema。完整仓库用于开发；构建云镜像时从仓库根目录作为 build context，将共享包一并安装。普通 wheel 提供 Python 契约代码，fixture／完整目录快照仍随仓库管理，不声称它们已打入 wheel。

本地交接检查与 B 的 R01 离线练习分别验证契约。远端 PR #9 包含 R01 练习脚本，真实模型与云端发布另需实际证据。A/B/C 为云端工程选择并锁定 AgentArts／LangChain／LangGraph／MCP 客户端依赖，在自身环境核对兼容，不把这些依赖装入 backend，也不据现有 relay SDK 锁文件推断云端兼容。

## 3. 三个环境与普通 REST 开发的区别

```text
浏览器 → 本地业务 API → PostgreSQL（业务权威）
                    ↓ 后续 worker，事务外调用
              AgentArts 高代码应用（A 主图，B/C 子图）
                    ↓ 出站 MCP 客户端
              公网 relay／MCP 服务（A）
                    ↑ 本地 connector 主动领取、执行、回传（A）
               本地确定性 T 服务／业务回执
```

这是设计链路，虚拟样例通过不表示这些进程已部署。云端不能访问手机的 localhost 或局域网 IP，不能直连 PostgreSQL；浏览器不使用 MCP，也不持有平台／服务凭据。视觉帧经受控私有媒体引用进入 R01，不把视频装进 MCP 命令队列。

| 常见误用 | 本项目必须这样处理 |
| --- | --- |
| 把 T01—T07 当成手机上已开放的 /tools HTTP 路径 | 云端通过 MCP 初始化、tools/list、tools/call；/tools 是业务能力映射，不是已注册的公开路由 |
| 直接把远端 discovery 的完整入参 Schema 交给模型 | 模型只看 model_input；可信包装器注入 execution_id／operation_id 和受控授权，不能让模型编造身份 |
| HTTP 200 就算成功 | 同时判断 MCP JSON-RPC error、isError、structuredContent 内 ok/error，再按逐工具输出模型校验；业务失败不是空库存 |
| 网络断开后用新 ID 再发一次写请求 | 从持久 checkpoint 恢复原 execution/operation 与规范化内容；先核对旧回执，不能换 ID 重做 |
| 把 MCP／SSE 当成持续离线任务或网页消息通道 | MCP 是工具协议，网页 updates SSE 是业务通知；JSON／请求范围 SSE 都要解析完整响应，不能把首段文本当终态 |
| 共用一个“万能 token”给所有图和模型 | 平台入口、MCP grant、connector／coordinator、设备、浏览器 Cookie 分开；模型不接触这些凭据 |
| 规划后直接自批并写入用户目标 | 独立 reviewer invocation＋受限提案引用，T04／T05 绑定版本和 hash；显式健康变化仍由用户 W11 确认 |

## 4. 冻结输入／输出，避免编号串线

| 设计映射 | 请求／响应 | 负责人和用途 |
| --- | --- | --- |
| **R01** | fridge_bridge.vision.VisionRequest → VisionObservation | B：WF_VISION；event/version/inference_run/原帧证据关联 |
| **R02** | fridge_bridge.runtime.PlannerRequest → EntryResponse | A 统筹主入口，C 接 meal／health。review 仍独立 |
| **review** | ReviewerRequest → RuntimeResponse | C：独立复核调用；planner_invocation_id 必须与当前 invocation 不同 |
| **night** | NightRequest → RuntimeResponse | C：固定 batch、画像版本与证据；不是用户任意画像 patch，也不声明新的 R03 活动路由 |

runtime.py 的 RUNTIME_INPUTS／RUNTIME_OUTPUTS 和机器目录是同一映射。此前 v0.2 目录误将 R01 指向 PlannerRequest、R02 指向 ReviewerRequest，本轮已修复到原 v0.1／批准范围的编号。不要按错误快照开始开发。

R02 EntryResponse 在通用终态字段外必有 domain／stage，与既有任务结果展示字段对应；它们是业务路由／阶段标签，不允许模型指定家庭或直接改后端任务 state。needs_input 映射后端 waiting_user；failed 必有 error 且不能带假成功答复／提案。R01 返回识别观察，不返回聊天 EntryResponse。

共享导入：

```python
from fridge_bridge.vision import VisionRequest, VisionObservation
from fridge_bridge.runtime import PlannerRequest, EntryResponse, ReviewerRequest, NightRequest
from fridge_bridge.business import BUSINESS_INPUTS, prepare_tool_call, validate_business_result
```

不要从 `app.*` 导入 DTO，不需要把 backend 的 Python 路径塞进云镜像。backend 旧模块保留兼容导出，和共享包是同一个类型，不是两份字段定义。

## 5. 工具、权限与恢复

| 运行角色 | 工具范围 | 必须单独保证 |
| --- | --- | --- |
| planner | context、proposal_create/get/validate、nutrition_estimate | kind 受 grant 限制；meal 与 health 都由 C 交付，权限按调用身份及提案种类区分，不因成员名字赋权 |
| reviewer | context、proposal_get/validate、review_record | 仅被授权 result_refs；独立调用，不得 self-review 或提交其他提案 hash |
| night | context、proposal_create/get/validate、profile_commit | 仅 profile_inference、固定 batch 和画像版本；不可修改明确禁忌／已确认目标 |

完整名称均带 `fridge_` 前缀，见[七工具目录](../../packages/bridge-contracts/schemas/business_v0.2.json)。**C 不是永远使用 reviewer 身份**：健康规划、独立复核、夜间分别使用对应角色和独立授权。

模型输入不含 execution_id、operation_id、grant、家庭／设备 ID 或任意 URL。可信包装器调用 prepare_tool_call，并在首次网络发送前原子保存 ToolCheckpoint。checkpoint、MCP 调用和 ID 生成由工程侧实现。写工具需 operation_id，读工具省略或 null。所有工具均需 execution_id。在线契约统一使用 result_ref。

401／403 停止使用失效授权，409 读取新状态或核对旧操作；OUTCOME_UNKNOWN、断开、迟到与 ACK 丢失不能解释为“没写入”。旧租约代次或已撤销请求只对账，不重新送回原图。具体错误与超时关系见通信规范；中转 SDK 共同组合、授权实现与生产参数仍需实际核实，不由本页整体批准。

<a name="handoff-by-role"></a>

## 6. 按角色交接功能

- **A** 交主智能体的请求分流、终态及独立复核调用。与 B、C 对齐各能力的输入输出和权限。
- **B** 交①的 R01 观察及②的食品分析结果，样例包含可见证据、未知项、计算口径和来源。
- **C** 交③健康草稿、④菜谱草稿和独立复核、⑤夜间整合。meal／health 与 reviewer 按独立权限调用。⑤接收 A 的本地调度从 PostgreSQL 读取的增量记录，输出关联证据批的偏好推测，通过 T07 校验后写回 PostgreSQL。AgentArts 记忆库可选用于对话记忆。详见[⑤功能需求](../方案/智能体功能需求.md#night-requirements)。

实际接口字段以 v0.2 为准。现有检查脚本的 `--role B`、`--role C` 为旧样例分组，跨模块核对用 `--role all`。分组名称仅用于选择 fixture。

## 7. 本次交接状态

历史契约检查结果见[2026-10-30 B/C 交付前检查](../开发/开发与联调记录.md#bc-validation)。当前两周阶段按功能和接口依赖推进，联调结果按实际证据更新。

## 公共事项统一口径

本节为 A 根据本轮授权确定的方案与接口边界。A 即用户本人，同时承担业务后端、数据库、RAG 知识库和最终集成责任。主进程指 A 的统筹进程，数据库专项属于 A 负责范围内的实现任务。

- **交接责任**。A 主进程维护内部交接说明和调用层适配，B 的①维护观察输出，②维护消费适配，数据库专项维护获批的数据能力。依赖与未实现项随交接说明登记。
- **公共修改权**。公共契约、入口接线、jobs 约束和依赖由 A 指定每项变更的唯一修改人，A 审核并统一集成。①②和数据库专项通过原任务交接需求，跨分支整合由 A 执行。
- **十进制与精度**。原始十进制按原文、单位和来源无损保留。计算精度、结果舍入和展示精度分别记录版本。②新计算策略采用局部 Decimal 上下文 `precision=50`，表示 50 位有效数字。原始数据经校验后参与计算，聚合完成的结果按两位小数 `ROUND_HALF_UP` 舍入，展示默认两位。原始记录和已舍入结果分别保存，展示值仅用于显示。当前四位能量换算的兼容策略固定为旧版精度 28、`ROUND_HALF_EVEN`、四位小数，并通过旧样例回放核对。T06 旧版沿用这项兼容策略，迁移到 50 位或改变舍入必须显式升级契约及策略版本。新两位结果从原始数据按新策略计算，禁止先取旧四位结果再舍入。超出受支持计算范围时明确失败并保留原始数据。[Python Decimal 文档](https://docs.python.org/3.12/library/decimal.html)
- **共享算术归属**。指定 `packages/nutrition-core` 为后续共享纯 Python 算术模块位置，B 的②维护算法和计算用例，A 作为公共维护人与发布审核人。②和后端 T06 分别通过适配层复用同一模块及对应版本策略。数据库专项负责无损存取和映射。该目录与依赖接入随获批实施任务建立。
- **固定资料视图**。由 A 的业务后端生成并核验，按授权用户／家庭、业务对象、任务和输入版本冻结，绑定资料版本、内容摘要与计算策略。生命周期从任务受理并生成视图开始，截止于任务截止、授权到期或资料有效期中最早的一项。任务完成后作为可追溯记录保留，后续任务建立新视图。上游绑定版本变化、资料撤回、来源版本失效或授权撤销时立即使相关视图退出可发布范围，在途任务停止发布或以新视图重新执行，已完成结果标记来源失效并撤销当前资格，保留历史证据。历史保留与实际清理由已批准的数据策略管理。
- **后端可信证据**。上游版本核验、可信逐项确认和观察产物持久化均由 A 的业务后端负责。确认必须绑定同一作用域内的原事件、观察版本和具体条目，并保留确认来源及原始输入。①②消费后端提供的核验结果和证据引用，摘要和模型自述不足以证明版本或逐项确认。资料视图、观察及发布能力以真实接入证据验收。
- **三态与显式冲突**。先核验家庭、用户、业务对象、观察条目及版本的作用域，再使用可信接入层从原始请求提取并持久保留的 `provided_fields` 判断显式字段。布尔字段区分 true、false 和未知，缺省或 null 按未知处理。双方均显式提供非空值且相矛盾时阻断自动消费，等待可信确认或纠正。默认填充的 false 不构成显式冲突证据，也不能覆盖旧显式 true。归一化或 `model_dump` 后补出的默认字段不追认为用户显式输入。
- **发布原子性**。A 的后端在一个 PostgreSQL 事务中核验任务状态、作用域、上游版本、视图有效性和当前发布代次，并完成结果写入及当前指针更新。使用锁或条件更新保证核验与更新之间无并发空隙，撤回流程使用同一套版本与锁规则。模型推理在事务外执行。核验失败或无法核实时，本次结果不得成为当前发布结果。重试复用原任务与幂等标识，只恢复同一操作的结果，旧代次和迟到结果不能重新夺取当前指针。
- **共同集成基线**。本批代码统一从 main 的 `cacd0244a7eeaf11aa0a86412f40ce067d4867d6` 开始，PR #13 已包含 PostgreSQL 业务／relay 基础设施、两条迁移树和 RAG 开发配置。302项离线测试通过，90项真实数据库相关测试按本轮授权跳过。数据库专项可开始内部ORM、repository／service源码和离线测试，真实数据库执行、正式注册及权威接线分别按具体授权推进。完整字段、样例和文件归属见[实施答复与授权](食品分析/实施答复与授权.md)。

本节确认方案及维护分工。新增工具、路由、迁移和数据库操作须以具体实施任务授权为依据。上述集成测试覆盖离线子图与契约，云端模型、AgentArts 和数据库端到端验证分别留证。
