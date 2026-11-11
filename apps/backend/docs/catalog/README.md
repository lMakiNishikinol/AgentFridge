# ①食品目录查询交付（待 A 接线）

基线：远端 main `2b056cc`，隔离分支 `feat/food-catalog-query-20261110`。
旧 `food-catalog-persistence` 未提交草稿仅只读参考，未覆盖、复制合并或执行旧迁移。
本模块提供食品身份与目录分类；不运行识别、营养、保存或库存算法。

## 文件归属与上线状态

本分支唯一修改人为目录进程：`app/catalog/`、`tests/catalog/`、`docs/catalog/`。
按当前新 DTO 交付源码、样例和测试，DTO 位于模块内 `schemas.py`。
公共 DTO 发布与可信调用层由 A 接入，不以重复字段讨论阻塞本批提交。
未修改 `vision/`、提示词、识别算法、公共包、应用入口、ORM 注册和任何正式迁移。

以下由 A 登记唯一修改人并接线：`app/application.py` 挂载 router、
`app/db/models.py` 注册三表、公共 DTO/OpenAPI、服务身份鉴权入口以及正式迁移。
迁移 revision、文件名和父版本由 A 分配；核查时 PostgreSQL 链头为
`20261110_pg_0002`。不得套用旧 MySQL `20261109_0005` 草稿。
本批无数据库初始化、种子导入、迁移执行、真实写库或收费调用。

## 消费接口

拟挂载的只读端点：`GET /api/v1/catalog/foods/resolve?name=西红柿&locale=zh-CN`。
唯一查询字段为 `name`（1–255 字符，规范化后也必须非空且不超长）和
`locale`（默认 `zh-CN`，如 `en`、`en-US`）；不接受 `household_id` 等额外字段。
名称使用 NFKC、casefold 和空白折叠，版本 `nfkc-casefold-space-1`。
无拼音、子串、语义、向量或相似度推断；不同 locale 不自动回退。

路由复用 `CurrentPrincipal` 的服务端会话鉴权，由 principal 取家庭作用域，
复用项目 `Envelope` 和错误处理。当前尚未挂载到主应用，不能声称线上 URL 可调用。
①智能体若需要服务到服务调用，必须由 A 提供可信鉴权适配；不能伪造 Cookie、
让模型提供家庭 ID 或把内部函数视作授权工具。内部适配调用：

```python
from app.catalog.schemas import CatalogQuery
from app.catalog.service import lookup_catalog

# authenticated_scope 必须来自 A 的可信后端鉴权上下文。
result = lookup_catalog(session_factory, authenticated_scope.household_id,
                        CatalogQuery(name=raw_name, locale="zh-CN"))
```

`status`：`matched` 为恰好一个稳定 food_id；`ambiguous` 为两个或更多；
`unmatched` 为成功查询但零候选。候选按 food_id 排序，该顺序不是推荐顺序。
同一食品命中多个记录只返回一个候选，但保留所有证据。
数据库异常是 HTTP 503 / `UPSTREAM_UNAVAILABLE`，`ok=false,data=null`，
没有成功结果的 `status`；422 为输入错误，401/403 为鉴权错误。消费端必须先判断
HTTP/Envelope，禁止把任何异常或错误响应转成 `unmatched`。

每个候选包含 `food_id`、`food_version`、标准名称、目录分类的
`category_id/name/version`，以及每条命中证据的
`kind/record_id/record_version/matched_text/source_ref/source_version`。
最外层保留原始查询、规范化查询和规范化版本。
目录分类与视觉 `fresh/leftover/snack/unknown` 含义不同，不自动覆盖视觉分类。

## 可见性、冲突与版本

标准食品及分类全局可见；alias 的 `household_id=NULL` 表示全局别名，
非空则仅对应认证家庭可见。SQL 在关联条件中同时过滤家庭、locale、active 状态及
规范化版本，另一家庭的别名不参与查询或返回。响应不包含家庭 ID。
仅返回 active 食品和 active 别名，分类为食品的显式外键，不猜分类。

标准名、全局别名、当前家庭别名取并集，无优先覆盖。
同 food_id 合并全部命中证据；不同 food_id 返回 `ambiguous`。
本批以此策略为准，旧工作区草稿“家庭别名优先覆盖”的策略不再适用。
跨食品同名允许存在并返回歧义；家庭别名不会把全局冲突静默改为唯一匹配。
家庭别名必须指向已有标准 food_id，本批没有家庭自定义食品或别名写接口。
全局别名相同名称/locale/目标的重复由 PostgreSQL 部分唯一索引约束；
家庭别名用家庭/名称/locale/目标唯一约束，不禁止不同目标的歧义。
停用别名不命中，停用食品不返回，也不创建替代食品身份。

food_id 为人工维护的持久身份，禁止按名称生成或因改名重新分配，也禁止复用旧 ID。
食品名、分类归属、状态、来源改变时食品版本递增；分类名称变更时分类版本递增；
别名目标、文本、作用域、状态、来源变更时别名版本递增。
写入方须存储与规范化版本相符的 normalized 字段；本批没有写入端。
三类记录的版本从 1 起；查询用一条 SQL 取得一致语句快照。
这是当前版本读取，无历史版本查询。消费者应保存当次完整结果作为匹配依据快照，
不能只凭旧 ID 重新读取后声称复现了历史匹配。

## 观察和事实复用边界

已核查 `VisionObservation` 包含原始名称、图像证据、供应方版本及事件绑定。
`analysis_data` 已有 `AnalysisObservation`、`AnalysisItemConfirmation`、
`AnalysisFactEvidence` 和来源版本存储。本批不另建识别任务、观察、确认、事实表。
①消费适配由独立进程实现，目录查询不自动写上述表，不创建确认或库存变化。
匹配依据如何关联现有逐项事实、是否需要目录专属 source_kind/source_ref，
交 A 和既有存储负责人决定；不把目录匹配直接当成用户确认。
`ambiguous` 必须保留所有候选，`unmatched` 保留原名；不得取第一项强行确定。

## 脱敏样例与离线验证

`seed.draft.json` 为三种蔬菜、一个目录分类及三个别名的合成最小草案；
“青菜”故意指向两个食品。所有 ID 和来源仅用于演示，未导入数据库，
不是经审核的权威食品分类。`SeedDraft` 只校验结构、唯一身份及引用完整性，
无连接数据库的导入命令。正式种子需 A 审核后固定 ID、来源与版本。
`responses.example.json` 给出唯一匹配、多候选、未匹配和查询失败的完整 Envelope。
其中额外包含三类来源同 food_id 合并和三类来源不同 food_id 歧义样例；
专项测试覆盖这两种情况，并交换返回行顺序，防止重新引入来源优先覆盖。

复验使用 F 盘已有解释器，不安装或更改共享环境。PowerShell：

```powershell
$root = 'F:\smart_yolo\worktrees\food-catalog-query-20261110'
$env:TEMP = "$root\.tmp"
$env:TMP = $env:TEMP
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = "$root\apps\backend;$root\packages\bridge-contracts\src;$root\packages\nutrition-core\src"
$env:RUFF_CACHE_DIR = "$root\.tmp\ruff"
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
Set-Location "$root\apps\backend"
$python = 'F:\smart_yolo\AgentFridge-b-analysis-data-dto-compat\apps\backend\.venv\Scripts\python.exe'
& $python -m pytest tests/catalog -q -p no:cacheprovider --basetemp "$root\.tmp\pytest"
& $python -m ruff check app/catalog tests/catalog
```

测试禁止外部 socket 连接，仅允许 Windows asyncio 内部唤醒 socketpair，
采用 Session 结果替身、PostgreSQL SQL/DDL 编译及独立测试
FastAPI 应用验证；没有执行 PostgreSQL SQL，不证明实际数据库的约束、隔离或迁移。
上线前由 A 完成正式迁移、索引/租户隔离实库复验、鉴权接线和部署验收。

本批验证：`tests/catalog tests/analysis_data` 共 173 passed（目录专项 21 项、
既有 analysis_data 152 项），Ruff 检查通过。首轮禁网钩子误拦 Windows asyncio
内部 socketpair，已修正并整组复跑通过，未放开外部服务连接。
提交前只读检查 GitHub 开放 Issue #8、#6 及 #8 最新内容，未发现新的目录约定。

现行策略补强批次：三类来源同 ID 合并证据、三类来源不同 ID 返回歧义及行顺序
反转均已覆盖，两个新增脱敏响应亦纳入 DTO 和策略断言。
本次重跑 `tests/catalog tests/analysis_data` 共 **175 passed**
（本目录专项 **23** 项、既有 analysis_data **152** 项），Ruff 通过。
此计数为目录分支本地验证，与主协调报告的①局部适配 175 项是不同测试集合。
当前源码、样例、测试沿用本模块新 DTO；公共发布、可信调用层及最终整合由 A 接入。

## 2026-11-11 种子校验缺陷修复

只读核对最新 main `a1c57c53228732c572ceb248ead68b8bcd65b042`：目录已通过
PR #24 合入，①局部消费适配已通过 PR #25 合入；目录模块和专项测试与前次交付
完全一致，仍有以下两处缺陷。因此从该 main 新建
`fix/catalog-seed-validation-20261111`，未跨分支合并或修改其他进程文件。

- 两个不同 alias_id 的全局别名，在名称规范化后相同且指向同一 food_id 时，
  SeedDraft 原先允许通过，但违反已有全局别名唯一索引。
  现按 `(normalized_name, locale, food_id)` 提前拒绝重复，涵盖首尾空白、
  NFKC 全角转换、casefold 和内部空白折叠。不同 food_id 的同名别名继续允许。
- 空种子没有食品或别名时，原先跳过 locale 校验。现 locale 字段始终复用
  当前 CatalogQuery 格式校验，不改变公共 DTO 或查询字段。

证据：新增 `tests/catalog/test_seed_validation.py` 13 项参数化用例，
修复前 **9 failed, 4 passed**，失败均为应拒绝的数据没有引发 ValidationError。
本次不引入种子导入、写库、迁移或来源优先覆盖；保持三类命中候选并集策略。
修复后在最新 main 的新工作区复验：**188 passed**（目录专项 **36** 项、
既有 analysis_data **152** 项），Ruff 与 `git diff --check` 通过。

修复分支复验时，将上方命令的 `$root` 改为
`F:\smart_yolo\worktrees\catalog-seed-validation-20261111`，
pytest 范围为 `tests/catalog tests/analysis_data`。所有临时文件、缓存均在该
工作区 `.tmp`，沿用 F 盘解释器。数据库、可信调用层及真实端口均未执行验证。

具体剩余项由 A 接入：公共 DTO 发布与可信服务身份调用、路由/ORM 注册、正式迁移
及授权后的 PostgreSQL 租户隔离/约束验证。本修复不依赖这些入口即可离线交付。

## 2026-11-11 不可存储文本的输入校验

进一步离线核查发现：`CatalogQuery(name="番\u0000茄")` 原先校验通过，
但 `psycopg.adapt.Transformer().as_literal()` 在没有任何连接的情况下直接抛出
`DataError: PostgreSQL text fields cannot contain NUL (0x00) bytes`。
原查询会进入数据库调用路径；种子的名称、分类和来源字段也未阻止这种内容。

现 normalize_name 提前拒绝 NUL，查询端返回 422 / `VALIDATION_ERROR` 且不打开
数据库会话；种子各类名称与来源字段也在校验阶段拒绝 NUL，不删除字符或猜替代名称。
DTO 字段、匹配并集策略和合法文本的规范化算法保持不变，仍使用原规范化版本。
`responses.example.json` 增加从独立测试应用实际采集的 422 Envelope；专项测试
逐字段比对该样例。503 继续专门表示查询失败，422 不是 unmatched。

新增 `test_storage_text.py` 14 项用例，修复前 **9 failed, 5 passed**：
包含驱动离线拒绝证据、查询/种子拒绝、路由不访问数据库、正常文本兼容性。
初次路由复现缺少测试应用 request_id 中间件，修正测试装配后重新复现，
确认失败为无效输入到达会话工厂。无真实端口、数据库或收费调用。
最终回归 `tests/catalog tests/analysis_data`：**202 passed**（目录专项 **50** 项、
既有 analysis_data **152** 项）；Ruff 和差异检查通过。
