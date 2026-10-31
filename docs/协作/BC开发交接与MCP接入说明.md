# B/C 开发交接与 MCP 接入说明

> 2026-10-30，交接给 B、C 的当前入口。沿用已批准 API01—API08、高代码云端路线、角色与原工时。字段以[跨业务通信 v0.2](../接口规范/跨业务通信契约_v0.2.md)及共享包为准，历史低代码截图不作为开发操作说明。

**给 B、C：本项目采用 AgentArts 高代码＋LangChain／LangGraph＋MCP（Model Context Protocol）＋公网中转＋本地 connector，开发方式与直接调用普通 REST 接口不同。当前交付包含共享契约、离线样例及 MCP SDK 本地测试；不代表公网 MCP、手机 connector 和云端应用已经打通。后端不实现 Agent。**

## 1. 能否直接开始

| 工作 | 当前判断 | 从哪里开始／谁还需补齐 |
| --- | --- | --- |
| B 的视觉输入／观察、菜谱提案、入口映射 | 可以按契约开始离线开发 | 从共享包导入 vision／runtime／business，运行本页开工检查 |
| C 的健康草稿、知识来源、独立复核、夜间批次 | 可以按契约开始离线开发 | health／profile_inference 以及 review／night fixture；知识与模型权限由 C 实际核实 |
| 云端 Agent 工程与发布 | 需要 B/C 在 apps/agents 实现 | 当前无 Agent 图、平台 SDK 入口、容器或云端依赖锁；本页脚本只做契约校验 |
| 云端经 MCP 操作真实库存／提案 | 当前不能当作现成接口使用 | A 补业务 T 服务、持久执行回执、relay 迁移／配置和 connector；B/C 提供共同版本的真实客户端证据 |
| 网页对话、设备识图与用户确认闭环 | 当前不能直接端到端验收 | W04—W06、W08、W10—W11 的执行链仍预留；不是访问文档 URL 就能得到成功 |

结论是“可开始共享契约及各自云端模块开发”，不能描述为“拉下代码就能跑真实全链路”。下列命令不需要数据库、手机、云账号、模型或公网 MCP。

## 2. 领取正确版本并独立复验

PR #5 未合并时，main 不含这套新增契约。新建只读复验副本可使用：

```powershell
git clone --branch feat/api-contracts-20261029 https://github.com/lMakiNishikinol/AgentFridge.git AgentFridge
cd AgentFridge
git rev-parse HEAD
```

已有工作副本先保留自己的未提交内容，Fetch 后核对 PR 的最新 head；遇到分叉或需要引入别的分支请 A 处理，不使用 reset --hard／强推替换个人工作。正式开发在 A 确认的任务分支进行；A 合并后再按协作规则从最新 main 开始。不要直接往他人的 PR 分支写代码。

前置工具：Git、Python **3.12**、uv。共享包的 Python 范围是 >=3.12,<3.13；这不是宣称整个 AgentArts 云端兼容组合已冻结。在仓库根目录执行：

```powershell
uv venv --python 3.12 apps/agents/.venv
uv pip install --python apps/agents/.venv/Scripts/python.exe ./packages/bridge-contracts
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role B
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role C
```

Linux／容器开发机将解释器路径改为 `apps/agents/.venv/bin/python`。首次安装会获取 Pydantic 和构建依赖；**安装完成后的检查不联网**。不必运行 backend、relay、MySQL 或 frontend。全团队检查使用 `--role all`。

正常结果包含 `mode=offline_contract_check`、`contract_ready=true`、`cloud_e2e_ready=false`、`external_requests=0`。B 检查 R01／R02 和 planner 五工具；C 检查 R02／review／night 和共享七工具。它们是模拟包验证，没有执行真实工具或业务写入；C 可检查所有 Schema 不表示任意一份授权都能调用七工具。

不要只把 apps/agents 单独复制出去：检查脚本还需要 packages/bridge-contracts 下的 fixtures 和 Schema。完整仓库用于开发；构建云镜像时从仓库根目录作为 build context，将共享包一并安装。普通 wheel 提供 Python 契约代码，fixture／完整目录快照仍随仓库管理，不声称它们已打入 wheel。

`apps/agents/scripts` 只有本次交接检查工具，**不是 Agent 源码已经完成**。B/C 后续为云端工程选择并锁定 AgentArts／LangChain／LangGraph／MCP 客户端依赖，在自身环境核对兼容，不把这些依赖装入 backend，也不据现有 relay SDK 锁文件推断云端兼容。

## 3. 三个环境与普通 REST 开发的区别

```text
浏览器 → 本地业务 API → MySQL（业务权威）
                    ↓ 后续 worker，事务外调用
              AgentArts 高代码应用（B/C）
                    ↓ 出站 MCP 客户端
              公网 relay／MCP 服务（A）
                    ↑ 本地 connector 主动领取、执行、回传（A）
               本地确定性 T 服务／业务回执
```

这是设计链路，虚拟样例通过不表示这些进程已部署。云端不能访问手机的 localhost 或局域网 IP，不能直连 MySQL；浏览器不使用 MCP，也不持有平台／服务凭据。视觉帧经受控私有媒体引用进入 R01，不把视频装进 MCP 命令队列。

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
| **R02** | fridge_bridge.runtime.PlannerRequest → EntryResponse | B 入口统筹，C 健康模块：main／health 对话入口；不是独立 reviewer 的编号 |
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
| planner | context、proposal_create/get/validate、nutrition_estimate | kind 受 grant 限制；B 的 meal 与 C 的 health 都是规划行为，不因成员名字赋权 |
| reviewer | context、proposal_get/validate、review_record | 仅被授权 result_refs；独立调用，不得 self-review 或提交其他提案 hash |
| night | context、proposal_create/get/validate、profile_commit | 仅 profile_inference、固定 batch 和画像版本；不可修改明确禁忌／已确认目标 |

完整名称均带 `fridge_` 前缀，见[七工具目录](../../packages/bridge-contracts/schemas/business_v0.2.json)。**C 不是永远使用 reviewer 身份**：健康规划、独立复核、夜间分别使用对应角色和独立授权。

模型输入不含 execution_id、operation_id、grant、家庭／设备 ID 或任意 URL。只有可信包装器调用 prepare_tool_call，并在首次网络发送前原子保存 ToolCheckpoint；共享函数不替 B/C 保存 checkpoint、不调用 MCP，也不生成 ID。写工具需 operation_id，读工具省略或 null；所有工具均需 execution_id。result_ref 统一命名，旧 proposal_ref 不允许在线混用。

401／403 停止使用失效授权，409 读取新状态或核对旧操作；OUTCOME_UNKNOWN、断开、迟到与 ACK 丢失不能解释为“没写入”。旧租约代次或已撤销请求只对账，不重新送回原图。具体错误与超时关系见通信规范；RE01 的 SDK 共同组合、授权实现与生产参数仍需实际核实，不由本页整体批准。

## 6. 各自开始做什么，以及交给下一位什么

B 先复验 `--role B`，按 handoff_v0.2.json 的 R01 处理未知食品／零食／黑袋与帧证据，再以 business_v0.2.json 的 meal 提案和 R02 main／health 入口开发图和可信工具包装；发布时交源码、依赖锁、镜像 digest、运行时入口、脱敏输入输出、版本和 Trace。没有真实工具时明确 fixture 模式，不把失败填成空库存。

C 先复验 `--role C`，按 health_proposal／night_proposal 和 review／night 请求开发有来源的健康草稿、独立审核与夜间总结。核对 source_ref、missing_fields、版本/hash 和独立身份；画像推断不覆盖显式限制。知识检索、模型调用和图属于云端代码，后端只做确定性守卫。

A 提供可用的 T 服务、业务／确认事务、worker、relay／迁移、connector、受限授权和媒体 adapter，再由 B/C 用真实平台版本接线。当前这些执行端未完成，不能要求 B/C 对着未启用 URL 联调。可先并行写契约／云端逻辑；真实联调必须等依赖就绪，不能勾选验收替代。

每人交源码／依赖锁／schema／fixture 与真实模式区别／失败样例；真实发布再补镜像／模型／知识版本、endpoint 与鉴权种类、Trace 和一次受限真实工具调用。字段或 Schema 变化在同一 PR 更新共享模型、机器快照和样例；所有内容先任务分支推送再 PR，B/C 可互审，**仅 A 可合并**。

## 7. 本次交接状态

开工前检查与本轮实际结果见[BC 交付前检查](../开发/BC交付前检查_20261030.md)。原三天节点、每人每周20h与团队六周360h不变；本页是既有联调交接材料，不另加一套免费工时或默认 B/C 已完成学习。
