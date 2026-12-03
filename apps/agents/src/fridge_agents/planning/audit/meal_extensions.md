# ④复热、改造、联网探索与独立复核交付

2026-12-03，Refs #51、#65，实施依据 A 的 #68 交接提交 `2b0a3aa1`。
沿未合并 #64 继续实现；保留③访谈、⑤和旧 new 规划，不合并 A 的文档分支。
本页记录实际图内代码和离线证据，不代表主图、真实模型、搜索、数据库或 AgentArts 已接线。
后续本轮复核进一步补齐了复核外层身份/期限守卫；最新③④⑤逐项状态见[验收矩阵](acceptance/README.md)，下方887项保留为本阶段历史记录。

## 实现与入口

| 入口 | 行为 |
| --- | --- |
| meal_evidence.py | CandidateDraft、来源逐步映射、ReviewEvidence、②绑定及 PreparationCheck；只在图内使用，边界重校验已有模型实例 |
| MealExtensionPlanner.plan | LangGraph 的 generate → hard_validate_and_rank；支持 new/reheat/remix，受限模型输出，制作核验端口默认缺失，不默认批准 |
| MealPlanningWorkflow.run | 保留旧 new；缺用户事实先返回，明确创新/覆盖不足时扩展，读取故障单列。搜索失败保留已有可行旧方案 |
| WebExplorer.expand | 只读 Search/Extract 端口，来源快照、摘要、调用回执、持久任务预算、部分失败与恢复 |
| GeneratedMealReviewer | 独立身份重读当前上下文、生成快照和可信制作核验；按步骤审查，不再用旧 new 全等重建否决创新 |
| review_generated | 注入保存/规则/身份/复核/记录/修订端口；至多修订一次，同提案新版本及新 hash 重新核验 |
| meal_demo | 8 组完整合成输入输出；旧 new、复热、改造、拒绝、缺项、部分搜索失败、拒绝推荐、无完整参考的实验 |

新生成输出为 **ExtensionResult，public_payload_ready=false**。mode 与 experimental 独立；模型新增步骤必须标实验，
不能把新结果塞进旧 MealPayload 后当作正式实验区/W11已支持。旧 new 的正式输出保持原结构。
营养无可靠计算结果时为 null，不补零，也不把整道熟菜拆成原料重复计算。

## 核心守卫

- 全部引用 leftover lot 的路径，包括旧 new、新 new、reheat、remix 和实验，消费②当前适用判断。
  绑定 context/input_version/inventory_version/lot_hash、判断有效期、原烹调及保存时间和已知成分。
  do_not_store 排除；needs_input/不适用/关键历史未知给具体缺项。conditional_storage 本身不构成复热或改造安全证明，
  还需要适用 mode 和精确候选的可信 PreparationCheck。
- 同一道熟菜保持整体 lot 引用；不重置保存起点或期限，不重复分配同一剩菜批次。
  所有用量与库存单位核对并汇总，不足/未知不能被常备声明覆盖。复热不允许补购或把新鲜配料藏进库存列表。
- 原料、熟菜成分、人数、器具、时长、指定批次、硬限制先筛，再稳定软排序。明确偏好先于历史，库存可完成先于补购，
  同分保留输入/RAG顺序，历史不放宽限制。未引用的配料不自动扣减，实际扣库仍由 A 的确认事务控制。
- 来源步骤要求真实快照里的原文；模型新增步骤不借链接冒充原文。原 RAG 来源保留 origin_version，
  图内 content_hash 使用共享 digest 对快照正文计算；它不是把旧源站摘要改称已验证全文。
- 每项生成候选还要有绑定 candidate_hash/context_hash/input_version 的制作适用性核验。
  未接端口或端口失败时不能产出可执行候选；已知硬失败在调用该端口前拦截。

## 搜索、预算与恢复

WebRecipePort 包含 `search(query, execution) -> SearchReply` 和 `extract(url, execution) -> RecipeSnapshot`。
A 将真实 Tavily 只读实现注入；没有端口时返回 disabled，没有持久化回调时拒绝启动搜索。
查询仅由授权库存中必要食材名组成，不发送原请求、身体自述、画像或身份；食材名称的来源和脱敏仍由可信读取层负责。
网页始终作为数据，模型只返回 CandidateBatch，不能签发工具调用、文件路径或数据库写入。

默认任务累计最多 2 次 Search、5 个 Extract，每次最多 5 个结果；数值由 WebPolicy 配置。
调用前必须持久化计数、稳定 operation_id 和 pending 回执；恢复检查计数与回执一致，输入版本在首次调用前即绑定摘要。
同版本重复请求复用缓存；输入变化须提高版本，不能靠补答、恢复或解析修复重置预算。
模型解析失败后读取已有网页资料，不重发 Search。超时/失败调用计入预算，不自动替换操作 ID 重试。
崩溃留下 pending 时返回 unknown，不再发同次调用；需 A 根据原操作回执处理后才能继续。

状态明确区分 disabled/not_requested/no_hits/unavailable/partial/budget_exhausted/unknown/ok。
先拒绝非 HTTPS、凭据 URL、本地/私有字面 IP 和异常端口；真实域名解析、重定向及实际请求超时由 A 适配器继续限制。
所有图内状态用 JSON 快照，不放开 checkpoint 反序列化白名单。

## 独立复核及一次修订

复核调用不得复用 planner invocation；核对保存回执、规则回执、当前上下文、完整输入摘要、确切生成快照、
版本/hash、来源原文、实际批次、②判断和制作核验。语义模型只看该选项所需的明确画像、条件、来源和相关熟菜证据。
通过集合不超过 T04 合格集合；推荐项被拒绝时阻断，不默默换推荐。
仅明确可修订的语义问题可给 can_revise；事实/权限/过期/绑定错误不能通过修订文字消除。
修订至多一次，保存同提案的新版本及新 hash 后重跑规则和独立复核；二次仍失败就停止。

这里复用 SavedDraft/RuleVerdict/ReviewVerdict 的图内绑定形状，候选 hash 是 ExtensionResult JSON 的 digest，
**不是**旧公共 ProposalCreate 的 proposal_hash。正式工具表达、T04/T05 与实验引用需 A 冻结后装配，不能直接调用旧 API 兜底。

## 运行及验证

Python 3.12.16；离线假模型/假②/假制作核验/假规则与假搜索端口，全部真实外部调用为 0，无业务写库。

```powershell
$env:PYTHONUTF8=1
apps/agents/.venv/Scripts/python.exe -B -m fridge_agents.planning.meal_demo --scenario remix
# 另可选择 new / reheat / leftover-rejected / missing-history / web-partial / review-rejected / no-reference-experiment
apps/agents/.venv/Scripts/python.exe -B -m pytest apps/agents/tests/test_meal_extensions.py apps/agents/tests/test_web_recipes.py apps/agents/tests/test_meal_extension_recovery.py apps/agents/tests/test_meal_demo.py -q --basetemp apps/agents/.local/meal-retest
apps/agents/.venv/Scripts/python.exe -B -m pytest apps/agents/tests packages/nutrition-core/tests -q --basetemp apps/agents/.local/meal-regression
apps/agents/.venv/Scripts/python.exe apps/agents/scripts/check_handoff.py --role C
```

最终完整回归：**887 passed，3 SDK skipped，41.93 秒**。旧③④⑤回归包含在内，跳过不计通过。
修改早期完整回归为 874/3，最终新增 CLI、版本绑定和复热配料反例后得到 887/3；两轮数字不相加。
Ruff 和 git diff --check 通过；共享契约检查 contract_ready=true、cloud_e2e_ready=false。

实际 FileCheckpointSaver 独立进程恢复已验证：搜索预算、来源、生成候选与回执完整还原，
同任务恢复不再调用 Search/Extract 或生成模型。制作判断恢复时仍按当前事实重新读取，不缓存过期适用性。
调用已返回但尚未保存回执的窗口由 A 端口/事务控制，局部测试不能证明生产恰好一次计费。

wheel 离线构建成功；核对 5 个新 Python 模块、fixture 和复热 Skill，解包后从仓库外目录运行全部 8 场景通过。
构建 TEMP/TMP 使用工作区 D 盘临时目录，缓存/日志/wheel不入库。

| 合成场景 | 实际结果 |
| --- | --- |
| new | 旧单餐提案保留；不额外搜索或生成 |
| reheat / remix | 固定模型生成候选，固定制作/规则与独立复核通过，仍未确认或写库 |
| leftover-rejected | 排除，无生成模型调用 |
| missing-history | 返回适用性/保存史缺项，无生成模型调用 |
| web-partial | 一源成功、一源超时，保留成功快照及失败记录 |
| review-rejected | 推荐项固定拒绝，不替换推荐 |
| no-reference-experiment | 端口 disabled；允许无完整配方的实验草稿，但只在明确的假制作核验和假复核下通过离线演示 |

## A/B 依赖与发布边界

| 负责人 | 必须补齐的真实接线 |
| --- | --- |
| A | 当前授权 T01、输入版本、指定批次与覆盖不足原因；主图选择模式/创新，挂接 MealPlanningWorkflow 和持久账本/模型回执 |
| B/A | ②适用范围及保存历史；熟菜快照与判断映射 LeftoverEvidence；精确工序的可信制作核验，不能只凭存储建议放行 |
| A | 真实 Tavily Search/Extract、超时/DNS/重定向/凭据管理、任务租约与未知回执处理；无配置保持 disabled |
| A/C | 冻结新候选、实验标志、逐步来源及生成 hash 的公共表达；真实 T04/T05、独立权限及 W11/实验区入口 |
| A | 试做版本、评分、明确好吃后幂等转历史；评价撤销保留追溯并撤销⑤证据重算，本轮不实现这些数据库事务 |
| A/B/C | 真实模型质量、Tavily、PG、MCP、AgentArts 及业务确认逐项留版本、日期、Trace 与结果；本轮没有发布 |
| A | 当前会话未提供 AOCI rules/overview/maintain；正式索引维护需可接入环境完成，未伪造 Receipt |

代码先沿现有 #64 上传供非作者 B/A 审查，仅 A 合并。默认生产工厂不自动启用新能力；撤回本次增量和显式绑定即可恢复旧行为，无迁移。
