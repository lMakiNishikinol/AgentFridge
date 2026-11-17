# 目录与营养参考只读审计工具

`scripts/audit_catalog_nutrition.py` 将 PR #35 报告第5节的复算口径整理为可复跑工具。
开工前已搜索 main 的审计/目录脚本：此前只有报告内代码，没有可复用的专项 CLI。
本脚本直接复用 `app.catalog.schemas.normalize_name` 和 `app.catalog.seed.SeedDraft`，
不再定义一套名称规范化、种子验证或在线目录候选策略。不导入 SQLAlchemy、数据库会话、
视觉代码或营养算法；只读取三个指定文件并写两个审计报告。

## 执行

在新工作区复跑当前 main 的278条资料（也可替换为其他同格式文件）：

```powershell
$root = 'F:\smart_yolo\worktrees\catalog-readonly-audit-20261115'
$python = 'F:\smart_yolo\AgentFridge-b-analysis-data-dto-compat\apps\backend\.venv\Scripts\python.exe'
$env:TEMP = "$root\.tmp"
$env:TMP = $env:TEMP
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = "$root\apps\backend;$root\packages\bridge-contracts\src;$root\packages\nutrition-core\src"
$env:RUFF_CACHE_DIR = "$root\.tmp\ruff"
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
& $python "$root\apps\backend\scripts\audit_catalog_nutrition.py" `
  --nutrition-json "$root\apps\agents\data\nutrition\fridge-common.catalog.json" `
  --sources-csv "$root\apps\agents\data\nutrition\fridge-common.sources.csv" `
  --seed "$root\apps\backend\docs\catalog\seed.draft.json" `
  --output-json "$root\.tmp\audit-main.json" `
  --output-md "$root\.tmp\audit-main.md"
$LASTEXITCODE
```

需要项目已有 Pydantic 和 bridge-contracts 依赖；不安装新包。命令支持从任意当前目录运行。
所有输入、输出、环境与缓存按项目规范留在 F:/smart_yolo。不要传入生产库导出或真实家庭数据。
工具固定以脚本所在仓库根目录为允许工作区，不接受调用者扩大范围。
CLI在读取任何审计输入、创建运行目录或写报告前，解析全部输入输出的实际路径，
拒绝项目外路径、`..`逃逸及符号链接/junction逃逸；直接调用audit函数也会检查输入。
临时目录固定为工作区`.tmp/audit`，缓存固定为`.tmp/audit-cache`，创建前同样核对实际路径。
设置TEMP/TMP/TMPDIR、XDG_CACHE_HOME、RUFF_CACHE_DIR、PYTHONPYCACHEPREFIX，
同步更新Python tempfile缓存并禁用字节码写入。已有输入防覆盖和硬链接检查保持不变。
本工具不防御其他进程在检查后并发替换目录链接；复跑时应保持工作区路径稳定。

退出码：0=JSON/CSV一致；1=存在数据差异，两个报告仍生成；2=文件/结构/种子/输出路径错误，
非正常审计结果。参数错误也返回2。未覆盖和名称歧义本身不会令退出码变成1。
有效输出路径显式指定，复跑会覆盖这些报告；拒绝输出路径覆盖任意输入，或两个输出指向同一
文件（含已存在的硬链接）。输入无效时不新建报告；已有旧报告不删除，必须检查本次退出码。

## 口径和报告结构

- `audit_version=catalog-nutrition-identity-audit-v1`；`normalizer_version` 来自当前目录代码。
  JSON记录三个输入的绝对路径、原始字节数和 SHA-256；不使用会随运行变化的生成时间。
  相同路径、内容和版本复跑得到相同报告。比较不同路径的数据时先对比摘要，而不是整份 JSON。
- `summary.statistics.primary_name` 只比较营养 food_name；
  `primary_and_declared_aliases` 比较 food_name 加显式 aliases 的候选并集。
  标准名、种子全局别名共同参与；规范化后全字符串相等，不截取生熟、部位或制法。
  主名/别名中的多个命中按食品 ID 合并，跨食品 ID 返回 `ambiguous`。
  同一条完全重复的依据只保留一次，不丢弃不同目录记录或不同名称角色的依据。
- 分类为 `unique_name_candidate`、`ambiguous`、`uncovered`，固定保留零值统计。
  `summary.name_coverage_rows` 单列覆盖行数（唯一候选加歧义）。
  单位为营养 JSON 数据行；若出现重复 record_id，报告所有行且明确报错，不能静默选一条。
  合法且 ID 唯一的数据与 PR #35 的 record_id 计数口径等价。
- `records[].nutrition_record` 保留营养 record_id、food_name、aliases、food_state 和完整 source
  对象（含来源 ID、标题、URL、版本），不读取或计算营养数值。
  `food_candidates[].candidate_food_id` 明确是候选；食品版本与每条证据中的目录记录 ID、版本、
  原名称、命中角色、规范化名称和种子来源版本均保留。
  营养 record_id 与 directory_record_id 分字段，不能互换。
- `nutrition_applicability=not_assessed`、`identity_confirmed=false`。
  名称唯一候选不代表食品身份已确认，更不代表该营养记录对状态、品牌、SKU或部位适用。
  JSON是审计证据而非可导入的 food_id 映射；不生成映射表、别名补丁、授权或任何写库动作。
- 当前只支持已有 `SeedDraft` 格式，全局且 `example_only=true`；locale 来自种子，营养资料
  未声明 locale 时不推断翻译。没有真实家庭别名，不能代表在线查询或正式目录覆盖。
  PR #35 中旧未审核工作区的9食品格式不直接支持，不能自动转换成正式种子；如需比较，
  必须另行显式准备与审核同格式演示输入，不能修改旧草稿或复用其ID为正式身份。
- 营养名称跨 record_id 冲突单独列在 `nutrition_name_collisions`；保留状态后的冲突列在
  `nutrition_name_state_collisions`。这与跨食品 ID 歧义不同，不合并计数。

`consistency.differences` 逐项列出：JSON/CSV重复 ID 及从1起的数据行号、CSV缺列、
missing_in_csv、extra_in_csv、food_name/food_state/source_url/source_version 的精确值差异。
来源字段比较不规范化，保留哪一侧原始值不同的证据；CSV用UTF-8读取并兼容BOM。
同一ID任一侧重复时不擅自挑选其某行做字段比较，重复本身已令一致性失败。
重复CSV列名、列宽错误、空CSV ID、缺少营养必要字段或无效种子属于输入错误，退出2。
缺失ID列单列为缺列差异，不伪造ID集合结果。JSON/CSV额外的非关键列不要求相同。

Markdown包含输入摘要、两种口径统计、状态分布、全部一致性差异、忽略状态的营养名称冲突，
以及每种目录结果最多3条样例；逐条完整候选和命中依据看JSON。它不是线上鉴权/资料适用性报告。

## 测试

```powershell
Set-Location "$root\apps\backend"
& $python -m pytest tests/catalog -q -p no:cacheprovider --basetemp "$root\.tmp\pytest"
& $python -m ruff check scripts/audit_catalog_nutrition.py tests/catalog/test_readonly_audit.py
```

新增测试禁止 socket 连接，覆盖主名/别名口径、全部证据合并、跨 food_id 歧义、生熟/制法不混并、
输入摘要及可重复性、JSON/CSV逐字段差异及重复/缺失ID、CLI退出码、输入保护、非法结构，
并对实际278条数据复现PR #35统计。不需要数据库、Milvus、网络或收费调用。

## 本次实际结果

工作区基线：`e0b4d8637132dbc4216bebf9fd7c6fd323f238a0`。
执行上述CLI退出0：278条营养记录、278个唯一 record_id；JSON/CSV关键字段及ID集合无差异。
两种口径均为覆盖2、唯一名称候选2、跨food_id歧义0、未覆盖276；
raw=195、cooked=45、packaged=38。
忽略状态的营养名称冲突2组（板栗、花生仁），保留状态后的冲突0组。
所有候选仍为演示身份候选，营养适用性未审核。
验证：目录专项共 **76 passed**（新增工具 **26** 项、既有目录 **50** 项），
Ruff和差异检查通过。仅本地提交；没有改动共享DTO、模型、迁移或①视觉代码。
入口路径补强后：**84 passed**（新增8项路径/运行目录测试），Ruff通过。
项目外5类参数、`..`及真实目录链接逃逸拒绝测试均通过，未跳过；Windows使用junction验证。

运行时生成 `.tmp/audit-main.json` 和 `.tmp/audit-main.md`，不将逐条审计结果提交为正式数据。
当前工作树输入的原始摘要为：

| 输入 | SHA-256 |
| --- | --- |
| 营养JSON | 3b0b9af60db3f3b71ef4af22fb8c90c22bf35798c2668b9abb5b760e4feb729c |
| 来源CSV | b095a28b73e268cf83c44f0114a0d59e321dc815a0c4f8df5033704649f2c5c5 |
| 目录种子 | 9a60f8fd64ce5a7d97ff5cb9b09fa210c9d1cc14ba36a2a6481e95a7f83eaa39 |

摘要记录实际读取字节，Git工作树的CRLF/LF转换可能令摘要与PR #35中直接读取Git blob的
摘要不同；不能据此单独认定语义数据变化。复跑会重新计算，原始字节变化也不会被隐去。
