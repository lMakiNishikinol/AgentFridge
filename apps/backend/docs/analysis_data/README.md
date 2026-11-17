# ②数据库 PostgreSQL 内部实现

## 2026-11-15 跨步骤拒收与当前指针检查

只读核实PR #34、#36均已合并；基线main e0b4d8637132dbc4216bebf9fd7c6fd323f238a0。新隔离工作区F:/smart_yolo/AgentFridge-b-analysis-cross-step、分支fix/b-analysis-cross-step-expiry-20261115，保留原各工作区。#36已补查询候选完整性、同ID多版本与未决竞争者检查，本批不重复实现。

| 请求场景 | 复用已有证据 |
| --- | --- |
| 输入版本/观察绑定改变 | test_actual_output_rejects_inconsistent_embedded_metadata的binding反例、test_wrong_food_index_cannot_attach_result_to_another_observed_item、权威VERSION_CONFLICT拒收 |
| 明确选择/最终记录/selected_refs矛盾 | test_explicit_input_selection_remains_distinct_from_final_basis、test_unselected_candidates_cannot_be_final_references及test_selection_ambiguity.py |
| 固定清单、资料版本、来源改变 | manifest摘要/来源闭包测试、完整来源依赖重建的幂等冲突、视图外引用拒收与withdrawal测试 |
| 同操作不同结果/依赖 | test_same_operation_different_complete_content_conflicts及test_same_operation_changed_complete_source_dependency_conflicts |
| 适用性/权威/版本/租约不可用 | 缺失/NotImplemented端口、非法评估返回值、缺失核验版本、过期/未知/无时区截止时间等已有测试 |

发现真实缺口：固定视图创建后来源有效期可缩短；_bound_result虽在适用性评估前核验较短截止时间，但发布时只传manifest.expires_at和授权截止时间给指针SQL，丢失实时来源截止时间。两个离线反例修复前失败：未过期时SQL边界收到过晚期限；评估过程中来源过期时仍放行并改变替身指针。

最小修复仅内部service：_bound_result返回已核实的最早有效期，发布最终核验后、暂存结果前再次检查，并把该期限传给现有数据库clock/CAS语句。未新增权威核验、公共字段或算法。新增归档回执存储失败反例，确认历史归档从不修改已有当前指针；异常继续向调用方传播。

本批仅新增3项测试。专项194项离线检查通过（178项单元/操作记录、16项SQL构造/编译），Ruff和差异检查通过。所有权威结果/时间变化均为合成替身；归档失败可能已有暂存结果，调用方必须回滚整个事务，不能把替身指针未动解读为真实数据库已回滚。发布在指针写入之后的任务终态或回执失败，同样必须依靠真实事务回滚。

待真实数据库验证：来源行锁与撤回/有效期缩短的并发互斥、SQL执行时跨截止时间的拒写、CAS竞争、结果/指针/任务/回执的原子回滚。真实授权、版本、租约和适用性端口仍需独立验证；本轮均未执行。演示两步选择不提供生产权威绑定；消费结构未交付部分仍待实际字段，不发明DTO。

## 2026-11-15 营养候选与明确选择的存储边界

基线main 2c628462feddc4f9846c018a9350a69371a9c792，独立fix/b-analysis-selection-storage-20261115分支。只读对照②工作区61903776266d14e1d978fc06f7e80d5e3ee8394e及验收工作区92230372911cb688e9f2e30bb7719835e80f9d5a（源码工作区干净）；没有复制、合并或修改②文件。

| 信息 | ②实际字段 | 现有持久化位置/边界 |
| --- | --- | --- |
| 原始输入和字段存在性 | input_snapshot.raw_input/provided_fields | frozen_input与完整payload双份一致性校验，不从候选生成 |
| 生效输入及明确选择 | input_snapshot.effective_input.nutrition_record_id | 原样保存；未提供不自动补为用户选择 |
| 候选/适用性 | nutrition_candidates；reference_queries.nutrition.candidates | payload完整保留，候选不是selected_refs |
| 最终依据 | nutrition_record_id、storage_advice.rule_id | 与selected_refs精确对应；固定清单内引用且对应查询matched/候选eligible |
| 完整资料/来源 | input_snapshot.data_view.manifest与input_snapshot.manifest | 原样保存ref+record、来源闭包、版本类型及摘要；不靠展示sources替代 |
| 食品项和版本 | binding、data_view_ref、manifest_digest | 沿用任务/观察/food_index/input_version/固定视图校验，不伪造演示绑定 |
| 数值 | nutrition_per_100g/nutrition_for_weight | 沿用十进制字符串、null、真实零及fiber_g往返测试，不新增计算 |

当前实际输出没有新增独立的“候选卡/选择对象”DTO，明确选择在输入nutrition_record_id，最终采用记录在结果同名字段，二者语义分别保存。固定视图唯一匹配可生成最终依据，不等于用户明确选择。后续若②交付新字段形状，需再按实际样本核对，不能声称尚未交付的字段已联通。

发现并复现三个缺口：额外候选可混入selected_refs、歧义查询却宣称选定、ineligible候选却宣称采用。修复前3项反例均错误放行；内部ResultSubmission现在拒绝这些矛盾，并核对输入明确选择与最终依据。未知/缺资料输出可保存候选且selected_refs为空；无上下文演示输出不能直接构成ResultSubmission。检查仅用于结构一致性，matched/eligible陈述不替代真实权限、版本及适用性核验。

新增7项离线测试，复用已有完整manifest、原始输入、null/零/fiber和历史归档往返测试，无新增表/公共DTO/算法。专项179项离线检查通过（163项单元/操作记录、16项SQL构造/编译）；真实端口、数据库、迁移及发布执行均为0项。解释器复用既有环境，PYTHONPATH指向本新工作区，所有缓存/临时文件仅在本工作区.tmp。

## 2026-11-11 适用性端口返回值加固

继续检查AnalysisAttempt创建：原先只比对binding JSON及input_digest，未比对独立保存的id/task_id/subject_user_id/input_version/confirmation_version/execution_generation/lease_generation；摘要正确但provided_fields非法的冻结输入也能暂存。八项反例修复前均错误放行。现核对这些字段与binding/expected一致，并复用FrozenInput验证结构，不改变原始内容或摘要。新增九项回归（含正常创建），累计172项离线检查通过（156项纯单元/操作记录，16项SQL构造/编译），没有真实端口或数据库操作。

同日继续核查不可变创建入口，发现观察记录创建时未核对event_id/event_version/inference_run_id，且资料行source_refs索引未与payload依赖核对。四项反例在修复前均错误放行；现在在append_immutable前拒绝VERSION_CONFLICT，避免保存后无法使用的矛盾记录。保留真实verify_creation权限核验，不凭字段一致性生成授权。新增六项测试包含两条正常路径；专项合计163项离线检查通过（147项纯单元/操作记录，16项SQL构造/编译），未执行真实写库。

基于main a1c57c53228732c572ceb248ead68b8bcd65b042建立独立fix/b-analysis-assessment-validation分支，保留原专项工作区。核对现有覆盖后发现：原测试覆盖合法needs_input/ineligible，却没有覆盖模型创建后被修改的适用性评估对象。

先以3项反例复现：eligible附带missing_fields或assessment_version为空仍可在离线替身中进入发布分支，非法eligibility被误报为确认不足。这是内部校验缺口，不是一次真实授权或写库验证。

修复_assess：端口缺失/NotImplemented明确UNVERIFIABLE；已返回的CandidateEligibility重新从字段数据校验，拒绝model_copy或可变列表绕过校验。返回类型、评估三态及公共接口均不变，不替代A的真实适用性或权威核验。未捕获其他端口/数据库异常，仍由调用方处理整个事务。

新增5项回归，修复后专项157项离线检查通过（141项纯单元/操作记录，16项SQL构造/编译）；Ruff通过。环境复用原解释器，PYTHONPATH指向本工作区，缓存/临时数据仅在本工作区.tmp。不安装依赖、不运行真实端口、数据库或迁移。

仍待真实环境验证的项目单列：A真实授权/版本/租约/任务端口及适用性实现；获准隔离库中的迁移、事务回滚、锁和并发测试。本修复无需等待这些端口交付。

## 2026-11-10 注册与正式迁移源码交付

A新增授权后，从合并后的main 583ec8b1ebd03bb408f6ee2b189c3f95b49730ad建立独立工作区F:/smart_yolo/AgentFridge-b-analysis-migration，分支feat/b-analysis-migration-20261110。原工作区全部保留。

- app/db/models.py显式注册现有10个分析模型；不增加HTTP、工具或权威入口，不代表真实核验已上线。
- 编号核查未占用后新增apps/sql/migrations/postgresql/versions/20261110_pg_0002_analysis_persistence.py，父版本20261109_pg_0001。冻结列、JSONB、TIMESTAMPTZ(6)、主键、家庭复合外键、检查与幂等唯一约束；迁移不导入运行时ORM，不插入资料、授权或业务数据。
- upgrade按依赖顺序建表，downgrade逆序删除本批10表，不动基线业务表。降级会永久删除分析历史、证据、授权及回执；执行前需另行授权并备份，Git回退无法恢复数据库数据。
- 离线迁移测试用操作记录器替换op，仅检查迁移图、记录定义、元数据一致性和SQL编译，不运行Alembic环境、不连接数据库、不执行DDL。
- tests/test_analysis_data_postgres.py单独交付4项真实库测试源码：事务回滚、并发重复回执唯一约束、跨家庭观察外键、JSONB版本类型/null/零/十进制往返。复用项目postgres标记和仅允许_test数据库的隔离fixture；该fixture会迁移并清理测试库，必须另行授权后运行。本轮仅collect-only，未运行fixture。这些测试不证明发布授权、租约或当前指针的完整并发协议。

本轮结果：152项离线检查通过（136项纯单元/迁移图及操作记录检查，16项SQL构造/编译），Ruff通过；真实库测试4项仅收集，实际执行0项。真实迁移、空库升级/降级、数据库元数据比对、事务及并发均未执行。A仍需在获准的隔离PostgreSQL中复验，真实权威端口缺失时继续阻断。

复验环境使用已有解释器F:/smart_yolo/AgentFridge-b-analysis-data-dto-compat/apps/backend/.venv/Scripts/python.exe；PYTHONPATH显式指向本工作区apps/backend和packages/bridge-contracts/src，已有导入位置测试通过。PYTHONDONTWRITEBYTECODE=1，TEMP/TMP/RUFF_CACHE_DIR及pytest basetemp均指向本工作区.tmp；未安装或改变共享依赖。

## 2026-11-10 ②实际输出接收与历史快照往返

本批继续修改内部schemas/repository/service、专项测试及本说明；没有修改公共DTO、ORM、模型注册、正式迁移或其他进程文件。

- ResultSubmission接收②的完整result，校验input_snapshot内raw_input、原始provided_fields、effective_input、固定as_of、binding及完整data_view/manifest与提交头一致。provided_fields不会由含默认null的raw_input重新推导。
- 非空calculation_versions必须与提交的计算、舍入、展示三项策略版本相同；未执行计算时保留null，不填写成“已执行”。选定参考必须与结果食品参考/保存规则ID及冻结清单一致，查询候选引用也必须属于同一清单。沿用已有逐条摘要、投影、来源闭包和整体摘要校验。
- 新增内部read_analysis_snapshot(identity, result_ref, read_authority=...)及Session注入包装。按家庭查询历史记录，重新核对完整快照与行内摘要/绑定，并调用A的analysis:read核验端口；没有该端口或显式读授权则UNVERIFIABLE。返回snapshot、request_digest、result_digest、currentness_checked=false，不返回“当前有效”的结论，也不改当前指针。
- 原样保留null、十进制字符串零值、carbohydrate_g及fiber_g、完整输出和来源资料。复用归档/幂等流程；相同操作与内容返回原历史回执，改变结果或完整来源依赖版本则冲突。没有新增营养算法。

测试样本fixtures/analysis_output_capture.json由②真实本地消费代码及现有共享算术执行产生，输入资料及授权陈述均为合成离线替身：

- ②源码提交：f813f2f93a05371460584326ea65f85713015d7c；共享算术提交：661bbe95eb496fe250f6de9360f5c4bc18c9c104。采集时确认②源码无未提交差异，未使用其未提交测试文件；只读导入这两个隔离目录的源码，没有复制或合并分支。
- 以样本所存context构造AnalysisContext，调用build_view_tools及build_analysis_agent，使用固定context.as_of时钟，保留result.model_dump(mode='json')。采集时禁用socket连接，没有模型、网络或数据库调用。
- partial_nutrition保留营养部分缺项、fat_g="0.00"、fiber_g=null及三个策略版本；leftover_rejection保留do_not_store和未计算状态。嵌入的verification陈述仅是输入证据，不能转成真实AuthorityDecision；后端接收测试显式标记example_only=true，禁止发布。

验证结果：140 passed，其中134项纯单元/状态替身（含JSON序列化和内存历史读写往返）、6项SQL构造/编译，真实数据库验证0项。Ruff与git diff --check通过。复用已有通用幂等/权限/发布边界测试，仅新增实际②输出交接及历史读取反例。JSON往返没有验证PostgreSQL驱动、事务提交、回滚、锁或并发。

复验命令沿用下方环境设置，将basetemp改为F:/smart_yolo/.review-tmp/analysis-output-review。仍依赖A提供真实授权/版本/租约核验、适用性适配、任务终态与入口接线；注册、正式迁移及真实PostgreSQL验证均未执行。

## 2026-11-10 内部加固与发布请求适配

继续在本地 feat/b-analysis-data-dto-compat 开发；只修改内部schemas/service、专项测试及说明，不整合其他分支。远端公共DTO分支已只读核实为99fcf8461dfd825eb766033631bdabc7cb937d03，与本工作区继承的公共文件相同。

已完成：

- ResultSubmission的嵌套candidate复用公共AnalysisCandidate校验，拒绝eligible仍缺信息、needs_input无缺项、重复或非法字段路径及绑定矛盾。发布/归档入口重新校验快照副本，修改过的Pydantic对象不能绕过摘要和业务字段校验。
- adapt_publication_request是内部纯适配函数：读取A已交付的发布请求、handoff、上下文快照、固定输入和显式选定引用，转换为内部ResultSubmission。校验作用域、视图、策略、原始输入/字段存在性及引用成员，不运行授权或SQL，也不选择第一条参考。
- 公共result/result_digest原样保存，候选及field_evidence另放元数据，不往result中补字段改变摘要。事实证据在结果快照中留存不等于创建了权威事实记录；权威创建仍通过A的verify_creation。
- 保留example_only标记；示例数据即使遇到放行的离线权威替身也不能发布。显式候选与结果内嵌候选矛盾时拒绝，不静默覆盖。
- 新增可选元数据字段没有提供时不进入旧格式request_digest，旧格式摘要及原操作恢复保持兼容；新请求显式元数据参与完整请求摘要。结果、依赖、证据和显式元数据变化仍触发冲突。
- 摘要及版本键JSON编码复用共享contracts函数，没有复制或修改公共DTO。保存十进制字符串、真实零、null和版本类型的行为保持。
- 权威verify/complete_task/verify_creation方法缺失或NotImplemented时明确UNVERIFIABLE。非布尔决定、未知授权版本、无时区或缺失截止时间不作为核验通过；数据库异常仍抛给调用方事务处理，不转换为成功。

发布请求适配不调用validate_analysis_publication来宣称运行时通过，不把上下文中verification='passed'等陈述转换成AuthorityDecision；发布仍需A注入真实权威端口并在同一事务核验。公共回执的提交时点转换、当前性读取、HTTP/MCP接线仍由A管理，内部事务内回执不冒充已提交的公共回执。

离线验证：118 passed，其中113项纯单元/状态替身，5项SQL构造/编译；Ruff与差异空白检查通过。测试运行时禁止Engine.connect和psycopg.connect。真实PostgreSQL、事务回滚/并发及正式接线均未验证，没有迁移或数据库操作。

复验命令（backend目录）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
$env:TEMP='F:/smart_yolo/.review-tmp'
$env:TMP=$env:TEMP
.venv/Scripts/python.exe -m pytest tests/analysis_data -p no:cacheprovider --basetemp=F:/smart_yolo/.review-tmp/analysis-data-hardening-02
```

尚依赖A的真实能力：可信身份/观察/确认核验、业务授权与撤销/代次/租约核验、适用性适配和任务终态更新；注册、正式revision及真实环境授权。缺失时默认阻断，不影响内部模块及离线测试继续开发。

## 后续内部兼容批次：2026-11-09

PR #15 已合并，公共DTO经PR #16交付。本批从 main 完整 SHA e5f13ce85c228bd95034f8e601324fe448867010 新建 feat/b-analysis-data-dto-compat，工作区 F:/smart_yolo/AgentFridge-b-analysis-data-dto-compat，原已合并分支及其他草稿保留。以下原首批记录保留作历史。

本批修改仅内部schemas/service、专项离线测试及说明：

- Binding和Policies直接使用 A 的AnalysisBinding/CalculationPolicies；ManifestRef继承RecordReference，完整记录和v2清单复用公共验证规则。食品序号、策略组合、版本非空/长度、来源必填、基准和条目上限均与已交付DTO对齐，不修改公共源码。
- v1直接委托A的legacy结构校验，保留原JSON、扩展元数据和摘要；不额外用v2条件重新解释旧记录。
- 原始provided_fields使用公共点分路径类型，检查所声明路径确实存在于raw_input，不根据归一化null补造字段。
- AuthorityDecision新增实际核验的authority_revision。缺失时阻断；计算/发布实际版本与预期不一致时阻断。实时视图资格回显该实际版本，不拿预期字段伪装核验结果。
- 补充22项公共兼容测试及3项授权回执测试；原75项保留。当前100 passed：95项纯单元/状态替身，5项SQL构造/编译。Ruff、差异空白检查通过。

复验（backend目录，禁止数据库连接）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
$env:TEMP='F:/smart_yolo/.review-tmp'
$env:TMP=$env:TEMP
.venv/Scripts/python.exe -m pytest tests/analysis_data -p no:cacheprovider --basetemp=F:/smart_yolo/.review-tmp/analysis-data-dto-tests-03
```

真实数据库、并发、事务回滚、正式接线均未验证。本批没有模型/DDL更改、正式注册、迁移或数据库连接。AuthorityGateway和CandidateAssessor仍是注入端口，默认阻断；公共DTO校验通过不证明运行时授权通过。

A仍需交付真实verify/verify_creation/complete_task及适用性适配、注册/迁移与环境授权。公共请求/回执的最终业务转换和事务提交后返回由A控制，未把本地内部结果宣称为已提交的公共发布回执。

## 基线、范围和接入状态

- 分支 feat/b-analysis-data-pg；严格基于 A 指定的 main 提交 cacd0244a7eeaf11aa0a86412f40ce067d4867d6。A 完整答复从交接提交 257ec38 阅读，没有把该提交或其他分支合入。
- 工作区 F:/smart_yolo/AgentFridge-b-analysis-data-pg。原 analysis-data、food-catalog-persistence、①②工作区均保留，不复制或清理其内容。
- 修改范围仅 app/analysis_data/、tests/analysis_data/、本专项文档。未修改公共 DTO、Base、模型注册、jobs、入口、路由、工具白名单、依赖声明或锁文件。
- 新模块继承共同 PostgreSQL Base，保持未注册。仅单独导入用于内部实现及离线编译，不由应用/Alembic注册入口导入。
- 没有数据库连接、DDL/DML、create_all、迁移或真实数据导入。下面的 SQL 是离线编译得到的 Markdown 草案，不是正式 revision。
- 不承担食品目录、营养算法或 RAG。算术复用②维护的 packages/nutrition-core，本模块只原样记录三项策略版本并核对冻结组合。

## 文件与已实现内容

| 文件 | 内容 |
| --- | --- |
| schemas.py | 本地输入、版本/摘要、完整 v2 manifest 验证、v1 原样读取、原始输入存在性、完整结果快照 |
| models.py | 10个未注册ORM：尝试、观察、逐项确认、事实证据、业务授权、三类资料版本、视图、结果、当前指针、服务操作回执 |
| repository.py | 注入 Session；显式范围查询、锁、不可变记录重复检查、数据库 clock_timestamp、指针条件写语句 |
| service.py | 固定视图/读取、独立归档、发布状态机、原操作恢复、授权事实存储门禁；默认拒绝未实现的权威校验 |
| tests/analysis_data/ | 纯单元、状态机替身、SQL构造/编译；自动阻断 Engine.connect 和 psycopg.connect |

analysis_source_versions 是三类资料的统一物理版本仓储，通过 kind/id/version_key 区分 nutrition_record、storage_rule、source_version；身份和版本不混用。version 列使用JSONB保留整数/字符串，version_key 为该值的 canonical JSON 字符串，整数1和字符串"1"有不同主键。摄像头图片不存二进制，不保存签名URL或凭据。

观察载荷保留 items 原始顺序和完整摘要；确认、事实分别保留观察版本和 food_index。provided_fields 保存 A 入口捕获的点分路径，不根据补过默认值的 raw_request 重建；normalized_legacy 不得冒充拥有原始字段存在性。事实存储本身不证明用户已确认或创建有权限。

## 固定视图、版本和字段冻结

已按《B_候选资格与资料清单_字段冻结补充.md》实施，旧提案及最终决定见 INTERFACE_FREEZE.md。

- candidate.eligibility 是字符串，missing_fields 独立；data_view.eligibility 是实时对象。营养字段为null不等于参考不适用。
- 新视图 schema_version=analysis-data-view-v2。nutrition_records、storage_rules、source_versions 为 ref+record；references 从三组ref按该顺序投影，组内保留冻结顺序。
- ref与record身份/版本严格一致；每条content_digest只对完整record计算；所有来源引用必须在同一manifest精确存在。重复、同版本不同摘要、同摘要不同完整内容、投影遗漏/多项/乱序均拒绝。
- freeze_data_view 一次读取显式所选营养、规则及全部来源闭包，固定完整内容。只按精确版本取记录，不查询latest；后续增加资料必须新尝试/新视图。
- 服务对所选精确记录采用确定性排序再冻结，形成稳定组内顺序；读取已保存manifest时绝不重新排序。A样例和其他合法生成者的原组内顺序同样保留。
- 整体摘要直接针对原JSON计算，保留version类型、数组顺序、时间字符串形式及十进制词法。读回验证后仍返回原JSON，不能通过Pydantic默认值/时间归一化改变旧摘要。
- v1按原结构、原摘要读取，不伪造缺失来源正文，不转换旧kind。用v1重新发布/分析需要A显式适配；当前服务对此阻断。未知版本返回 UNSUPPORTED_MANIFEST_VERSION。没有自动v1→v2转换。
- 当前冻结实现未创建全文/向量索引；资料索引和视图manifest都在同一调用方事务内保存。版本主键查询不会把数值版本变成字符串版本。

视图额外的可信 expected、固定as_of、输入摘要保存在内部视图行，不擅自加进A冻结的manifest结构。有效期取任务、授权、业务租约及资料期限的最早值。无独立资料期限时仍受任务/授权/租约限制。资格投影不进入逐条或整体摘要。

## Session、权威端口和返回语义

四个内部函数为 freeze_data_view、get_data_view、publish_analysis_result、archive_analysis_result。它们接收A开启事务后的 db Session；Repository要求事务已存在，不创建engine、不begin、不commit或rollback。调用方使用共同事务工具处理回滚/序列化重试。服务回执在调用方commit前仅是事务内拟提交结果，入口不能提前对外确认成功。

AuthorityGateway、CandidateAssessor是注入端口，不是已经交付的真实核验。缺省Authority始终UNVERIFIABLE；不存在“为了演示先返回passed”的产品实现。离线测试里的OfflineAuthority/OfflineRepo仅存在于测试目录。

A须提供：

- verify：最新家庭/主体/任务、观察和条目、输入与逐项确认、业务授权目的及撤销版本、当前执行/租约代次及期限、策略组合；同一事务内持锁核验。旧摘要不是权威证明。
- verify_creation：检查拟写入的实际观察、确认、事实、授权内容及来源创建权限；不能只确认调用方有某个通用字符串purpose。
- complete_task：同一事务内更新任务终态，冲突必须抛异常，由外层回滚全部结果/指针/回执。
- assessor：消费冻结输入与精确资料，返回适用性资格；显式选ID仍调用，不因ID存在就eligible。没有适配器时明确阻断。

成功发布要求完整结果中的candidate.eligibility=eligible、所选参考适用、视图有效及A权威核验通过。显式记录成员和摘要、策略组合、固定as_of、输入快照均再次核对。

锁顺序遵循A的 household→receipt→job→attempt→authority→按来源ID排序的资料→view→pointer。最终指针SQL含clock_timestamp截止和版本条件；任务完成、结果和回执使用同一调用方事务。A还须使撤回、撤销和代次推进遵循同一协议。源码和SQL编译不证明真实锁/隔离级别/并发已经正确。

原操作按家庭、服务身份、操作ID及action绑定，摘要覆盖完整输入、结果、依赖和三项策略版本。同操作不同内容拒绝。重放仍检查当前读取权限，只返回原操作回执，不重推指针；原回执published_current=true不表示当前仍有效。

归档与发布分开：archive_analysis_result必须显式传入独立archive_authority，并核验analysis:archive；不隐式复用发布授权。归档保留原观察/输入/资料，不改变任务发布成功状态或当前指针。授权均无效时不保留结果载荷，也不声称存在独立审计授权。

阻断以BlockedOperation(reason_codes)或StorageConflict抛出，A内部适配负责转成正式blocked回执。异常后调用方必须回滚，不能捕获后继续提交；尤其是指针或任务条件更新失败时。未实现公共错误映射、HTTP/MCP响应或后台重试接线。

当前发布指针仅是槽位记录，外部读取不能只凭其存在返回“当前有效”。get_data_view重新生成资料视图资格；完整结果的当前性读取和权威撤销接线仍由A完成。不同attempt/授权的代次比较语义及正式约束由A集成时复核，不能绕过权威端口。

## 离线验证与未验证项

执行环境：本工作区独立.venv，uv sync --frozen使用既有锁，缓存/临时文件均在F:/smart_yolo；没有修改共享Conda或editable源码指向。测试断言实际app和fridge_bridge源码路径属于本工作区。

运行命令（backend目录）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
$env:TEMP='F:/smart_yolo/.review-tmp'
$env:TMP=$env:TEMP
.venv/Scripts/python.exe -m pytest tests/analysis_data -p no:cacheprovider --basetemp=F:/smart_yolo/.review-tmp/analysis-data-pg-tests-06
```

最新结果：75 passed。其中70项纯单元/离线状态机替身，5项SQL构造/编译（10表CREATE TABLE编译、指针INSERT/UPDATE编译、两种版本类型的精确查询构造）。Ruff通过。

A提供的v1和v2人工样例已复核其原manifest_digest。反例覆盖资格独立、跨组kind、旧kind拒绝、清单遗漏/增加/乱序、重复、同版本不同摘要、修改record、缺来源、投影不一致、严格版本类型、v1原样读取和未知版本拒绝。

真实PostgreSQL验证：0项，未连接数据库。没有执行查询、DDL/DML、迁移、事务回滚、锁竞争或撤销并发测试，不以mock/SQL编译通过代替这些证据。

后续由A：发布公共DTO/权威适配，注册模型，分配正式revision，核对跨家庭jobs/users绑定及当前指针约束，安排隔离库迁移/事务/并发验证，再做正式接线。数据从既有MySQL草稿或其他分支迁移不属于本交付。

## Markdown DDL草案（不执行）

以下由当前未注册ORM离线编译，仅供A审核。不是正式Alembic revision，不自动发现或执行。没有生产升级/降级保证；不得据此运行create_all。A应补充角色权限或不可变性保护、核对历史行策略及实际PostgreSQL约束/索引。跨已有users/jobs的家庭一致性目前依赖A权威核验，不能把单列FK解释成已实现复合家庭约束。

<!-- OFFLINE_DDL_DRAFT -->

### analysis_observations

```sql
CREATE TABLE analysis_observations (
	version INTEGER NOT NULL,
	event_id VARCHAR(64) COLLATE "C" NOT NULL,
	event_version INTEGER NOT NULL,
	inference_run_id VARCHAR(64) COLLATE "C" NOT NULL,
	content_digest VARCHAR(64) NOT NULL,
	item_count INTEGER NOT NULL,
	payload JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_observations PRIMARY KEY (version, household_id, id),
	CONSTRAINT ck_analysis_observations_versions CHECK (version >= 0 AND event_version >= 0 AND item_count >= 0),
	CONSTRAINT fk_analysis_observations_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_item_confirmations

```sql
CREATE TABLE analysis_item_confirmations (
	version INTEGER NOT NULL,
	observation_ref VARCHAR(64) COLLATE "C" NOT NULL,
	observation_version INTEGER NOT NULL,
	food_index INTEGER NOT NULL,
	raw_request JSONB NOT NULL,
	provided_fields JSONB,
	evidence_refs JSONB NOT NULL,
	actor_ref VARCHAR(64) COLLATE "C" NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_item_confirmations PRIMARY KEY (version, household_id, id),
	CONSTRAINT fk_analysis_item_confirmations_household_id_analysis_ob_4cc4 FOREIGN KEY(household_id, observation_ref, observation_version) REFERENCES analysis_observations (household_id, id, version),
	CONSTRAINT ck_analysis_item_confirmations_versions CHECK (version >= 0 AND food_index >= 0),
	CONSTRAINT fk_analysis_item_confirmations_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_fact_evidence

```sql
CREATE TABLE analysis_fact_evidence (
	version INTEGER NOT NULL,
	observation_ref VARCHAR(64) COLLATE "C" NOT NULL,
	observation_version INTEGER NOT NULL,
	food_index INTEGER NOT NULL,
	field_path VARCHAR(255) NOT NULL,
	value JSONB NOT NULL,
	source_kind VARCHAR(64) NOT NULL,
	source_ref VARCHAR(64) COLLATE "C" NOT NULL,
	source_version VARCHAR(255) NOT NULL,
	actor_ref VARCHAR(64) COLLATE "C",
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_fact_evidence PRIMARY KEY (version, household_id, id),
	CONSTRAINT fk_analysis_fact_evidence_household_id_analysis_observations FOREIGN KEY(household_id, observation_ref, observation_version) REFERENCES analysis_observations (household_id, id, version),
	CONSTRAINT ck_analysis_fact_evidence_versions CHECK (version >= 0 AND food_index >= 0),
	CONSTRAINT fk_analysis_fact_evidence_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_attempts

```sql
CREATE TABLE analysis_attempts (
	task_id VARCHAR(64) COLLATE "C" NOT NULL,
	subject_user_id VARCHAR(64) COLLATE "C" NOT NULL,
	observation_ref VARCHAR(64) COLLATE "C" NOT NULL,
	observation_version INTEGER NOT NULL,
	food_index INTEGER NOT NULL,
	input_version INTEGER NOT NULL,
	confirmation_version INTEGER NOT NULL,
	execution_generation INTEGER NOT NULL,
	lease_generation INTEGER NOT NULL,
	lease_until TIMESTAMP WITH TIME ZONE NOT NULL,
	execution_not_after TIMESTAMP WITH TIME ZONE NOT NULL,
	state VARCHAR(16) NOT NULL,
	binding JSONB NOT NULL,
	frozen_input JSONB NOT NULL,
	input_digest VARCHAR(64) NOT NULL,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_attempts PRIMARY KEY (household_id, id),
	CONSTRAINT fk_analysis_attempts_household_id_analysis_observations FOREIGN KEY(household_id, observation_ref, observation_version) REFERENCES analysis_observations (household_id, id, version),
	CONSTRAINT ck_analysis_attempts_versions CHECK (input_version >= 0 AND confirmation_version >= 0 AND food_index >= 0 AND execution_generation >= 0 AND lease_generation >= 0),
	CONSTRAINT ck_analysis_attempts_state CHECK (state IN ('active','cancelled','superseded','completed')),
	CONSTRAINT fk_analysis_attempts_task_id_jobs FOREIGN KEY(task_id) REFERENCES jobs (id),
	CONSTRAINT fk_analysis_attempts_subject_user_id_users FOREIGN KEY(subject_user_id) REFERENCES users (id),
	CONSTRAINT fk_analysis_attempts_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_authorities

```sql
CREATE TABLE analysis_authorities (
	revision INTEGER NOT NULL,
	analysis_attempt_id VARCHAR(64) COLLATE "C" NOT NULL,
	service_identity VARCHAR(64) COLLATE "C" NOT NULL,
	purposes JSONB NOT NULL,
	scope JSONB NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	revoked_at TIMESTAMP WITH TIME ZONE,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_authorities PRIMARY KEY (revision, household_id, id),
	CONSTRAINT fk_analysis_authorities_household_id_analysis_attempts FOREIGN KEY(household_id, analysis_attempt_id) REFERENCES analysis_attempts (household_id, id),
	CONSTRAINT ck_analysis_authorities_revision CHECK (revision >= 0),
	CONSTRAINT fk_analysis_authorities_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_source_versions

```sql
CREATE TABLE analysis_source_versions (
	kind VARCHAR(32) NOT NULL,
	version_key VARCHAR(1024) COLLATE "C" NOT NULL,
	version JSONB NOT NULL,
	content_digest VARCHAR(64) NOT NULL,
	payload JSONB NOT NULL,
	source_refs JSONB NOT NULL,
	state_revision INTEGER NOT NULL,
	valid_until TIMESTAMP WITH TIME ZONE,
	withdrawn_at TIMESTAMP WITH TIME ZONE,
	superseded_at TIMESTAMP WITH TIME ZONE,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_source_versions PRIMARY KEY (kind, version_key, household_id, id),
	CONSTRAINT ck_analysis_source_versions_kind CHECK (kind IN ('nutrition_record','storage_rule','source_version')),
	CONSTRAINT ck_analysis_source_versions_state_revision CHECK (state_revision >= 0),
	CONSTRAINT fk_analysis_source_versions_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_data_views

```sql
CREATE TABLE analysis_data_views (
	analysis_attempt_id VARCHAR(64) COLLATE "C" NOT NULL,
	revision INTEGER NOT NULL,
	manifest JSONB NOT NULL,
	manifest_digest VARCHAR(64) NOT NULL,
	expected JSONB NOT NULL,
	as_of TIMESTAMP WITH TIME ZONE NOT NULL,
	frozen_input_digest VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_data_views PRIMARY KEY (household_id, id),
	CONSTRAINT fk_analysis_data_views_household_id_analysis_attempts FOREIGN KEY(household_id, analysis_attempt_id) REFERENCES analysis_attempts (household_id, id),
	CONSTRAINT ck_analysis_data_views_validity CHECK (expires_at > created_at AND revision >= 0),
	CONSTRAINT fk_analysis_data_views_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_results

```sql
CREATE TABLE analysis_results (
	analysis_attempt_id VARCHAR(64) COLLATE "C" NOT NULL,
	data_view_ref VARCHAR(64) COLLATE "C" NOT NULL,
	request_digest VARCHAR(64) NOT NULL,
	payload_digest VARCHAR(64) NOT NULL,
	snapshot JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_results PRIMARY KEY (household_id, id),
	CONSTRAINT fk_analysis_results_household_id_analysis_attempts FOREIGN KEY(household_id, analysis_attempt_id) REFERENCES analysis_attempts (household_id, id),
	CONSTRAINT fk_analysis_results_household_id_analysis_data_views FOREIGN KEY(household_id, data_view_ref) REFERENCES analysis_data_views (household_id, id),
	CONSTRAINT fk_analysis_results_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```

### analysis_current_publications

```sql
CREATE TABLE analysis_current_publications (
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	subject_user_id VARCHAR(64) COLLATE "C" NOT NULL,
	event_id VARCHAR(64) COLLATE "C" NOT NULL,
	food_index INTEGER NOT NULL,
	result_ref VARCHAR(64) COLLATE "C" NOT NULL,
	pointer_version INTEGER NOT NULL,
	input_version INTEGER NOT NULL,
	execution_generation INTEGER NOT NULL,
	authority_revision INTEGER NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	CONSTRAINT pk_analysis_current_publications PRIMARY KEY (household_id, subject_user_id, event_id, food_index),
	CONSTRAINT fk_analysis_current_publications_household_id_analysis_results FOREIGN KEY(household_id, result_ref) REFERENCES analysis_results (household_id, id),
	CONSTRAINT ck_analysis_current_publications_versions CHECK (pointer_version >= 1 AND input_version >= 0 AND execution_generation >= 0 AND authority_revision >= 0),
	CONSTRAINT fk_analysis_current_publications_household_id_households FOREIGN KEY(household_id) REFERENCES households (id),
	CONSTRAINT fk_analysis_current_publications_subject_user_id_users FOREIGN KEY(subject_user_id) REFERENCES users (id)
);
```

### analysis_operation_receipts

```sql
CREATE TABLE analysis_operation_receipts (
	service_identity VARCHAR(64) COLLATE "C" NOT NULL,
	operation_id VARCHAR(64) COLLATE "C" NOT NULL,
	action VARCHAR(16) NOT NULL,
	request_digest VARCHAR(64) NOT NULL,
	original_receipt JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	household_id VARCHAR(64) COLLATE "C" NOT NULL,
	id VARCHAR(64) COLLATE "C" NOT NULL,
	CONSTRAINT pk_analysis_operation_receipts PRIMARY KEY (household_id, id),
	CONSTRAINT uq_analysis_operation_identity UNIQUE (household_id, service_identity, operation_id, action),
	CONSTRAINT ck_analysis_operation_receipts_action CHECK (action IN ('freeze','publish','archive')),
	CONSTRAINT fk_analysis_operation_receipts_household_id_households FOREIGN KEY(household_id) REFERENCES households (id)
);
```
