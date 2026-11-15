# 新营养资料与标准食品目录的身份衔接核对

核对日期：2026-11-15。结论：现有目录查询可支撑①传递目录候选和匹配依据，不能单独完成②的营养资料选择。278 条营养参考中，与 main 的演示种子存在精确名称候选的仅 2 条，另 276 条未被该种子覆盖。**这 2 条不是已确认的正式 food_id 关联**；本次可验证的正式关联为 0，真实数据库覆盖未知。

本批只读比较源码与数据，交付本报告；未发现需要修复的目录内部实现缺陷。没有创建或修改营养算法、目录数据、观察表、映射表、公共契约、迁移或真实数据库，也没有执行向量检索、模型调用或外部营养来源验证。

## 1. 固定版本和数据边界

| 对象 | 固定版本与位置 | 性质 |
| --- | --- | --- |
| main | `2c628462feddc4f9846c018a9350a69371a9c792` | 本报告的共同基线 |
| PR #32 | `d626700fd18cab4f34294c4dcd81bd85533754e5` | 核查时 OPEN，未合入 main；不是已发布数据 |
| 营养 JSON | PR #32 的 `apps/agents/data/nutrition/fridge-common.catalog.json` | 278 条营养参考，mode=reference |
| 来源 CSV | 同提交的 `apps/agents/data/nutrition/fridge-common.sources.csv` | 278 行来源对照 |
| 当前目录 | main 的 `apps/backend/app/catalog/{models,schemas,service}.py` | 模型和查询能力，不是已审核目录数据快照 |
| 当前种子 | main 的 `apps/backend/docs/catalog/seed.draft.json` | example_only=true，3 个演示食品、3 条全局别名、1 个分类 |
| 旧草稿 | `F:/smart_yolo/worktrees/food-catalog-persistence/apps/sql/seeds/food_catalog.draft.json` | 未提交旧工作区中的 9 个演示食品，reviewed_by=null；仅作对照 |
| 旧营养示例 | main 的 `apps/agents/data/catalog.json` | 1 条生茄子营养参考，不能当成 food_id 目录 |

营养 JSON SHA-256：`ceb725cd65053480060d1f2695ca54a6340a2da1e3fa18f46d5e2fc8e83f7bdb`。

来源 CSV SHA-256：`cfd64d5efe073c94bca006c98c9b96d7d6ee5e12bbd8d8c9a91d1e13bccf08b7`。

旧种子原文件 SHA-256：`d7fb73e637590e438b6a1f92852f0b9eab1081b3f202e3b9203b6b659149273e`。未修改旧工作区、未提交其草稿。

未连接数据库，未读取任何家庭真实别名。仓库里没有本批可据以认领正式身份的已审核目录数据；因此不得把“源码里有 food_tomato”解释为生产库已有该身份。本报告也不推断生产库为空。

## 2. 统计口径与结果

以营养 record_id 为计数单位，每条只计一次。使用当前目录规范化规则 `nfkc-casefold-space-1`：NFKC、casefold、折叠空白，然后**全字符串相等**。不做子串、拼音、同义推断，不去掉生熟、部位、制法、无盐等限定。

分别计算两种口径：只查询营养 food_name；以及 food_name 加营养记录显式 aliases 的候选并集。后者仅用于本报告比较，不表示现有单名称查询已经支持一次提交多个别名，更不把营养别名自动写入食品目录。目录标准名与目录别名共同参与，按 food_id 去重；一个候选为“唯一名称候选”，两个以上为歧义，没有则未覆盖。

| 对照对象与口径 | 唯一名称候选 | 跨 food_id 歧义 | 未覆盖 | 合计 |
| --- | ---: | ---: | ---: | ---: |
| main 演示种子，仅营养 food_name | 2 | 0 | 276 | 278 |
| main 演示种子，含营养显式 aliases | 2 | 0 | 276 | 278 |
| 旧未审核草稿，仅营养 food_name | 5 | 0 | 273 | 278 |
| 旧未审核草稿，含营养显式 aliases | 6 | 0 | 272 | 278 |

两个 main 候选是 `china_cdc_fct_405` 番茄/raw、`china_cdc_fct_452` 小白菜/raw，分别仅在演示范围碰到 `food_tomato`、`food_pakchoi`。没有授予或升级这两个 ID 的正式身份。

旧草稿新增的四个名称候选为：苹果 `china_cdc_fct_613`/raw、鸡蛋 `china_cdc_fct_978`/raw、牛奶 `china_cdc_fct_916`/packaged、生大米 `china_cdc_fct_280`/raw。其中生大米通过营养显式别名“大米”与旧草稿精确相遇，故 primary 口径少一条。旧草稿不构成可复用的正式目录数据。

“歧义 0”仅指这批营养记录的声明名称与演示种子相交的结果。目录本身的“青菜”仍同时指向两个演示 food_id；但 278 条营养记录的 food_name/aliases 均没有“青菜”，故没有被此统计触发。不能据此删除歧义处理或改成家庭别名覆盖。

### 营养数据完整性和状态

278 个 record_id 唯一；来源 CSV 的 278 个 record_id 唯一且集合完全相同。逐条对照 food_name、food_state、source.url 和 source.version，JSON 与 CSV 全部一致。278 条记录均未提供 food_id；本报告没有补填。

| food_state（原值） | 记录数 |
| --- | ---: |
| raw | 195 |
| cooked | 45 |
| packaged | 38 |

来源提供方：中国疾控中心营养与健康所 257 条、USDA FoodData Central 21 条。来源统计描述文件声明，不是对外部页面、使用许可或适用性的重新审核。

按来源 CSV 的原始 group 分组，main 演示种子的缺口如下；group 是营养资料整理分组，**不直接成为目录分类**。

| CSV group | 总数 | main 种子未覆盖 |
| --- | ---: | ---: |
| 蔬菜 | 59 | 57 |
| 水果 | 31 | 31 |
| 菌菇海藻 | 14 | 14 |
| 肉禽 | 43 | 43 |
| 鱼虾蟹贝 | 32 | 32 |
| 蛋、乳与豆制品 | 33 | 33 |
| 主食及常备食品 | 30 | 30 |
| 冰箱常用酱料及腌菜 | 15 | 15 |
| USDA：同食材状态或制法的国内参考缺项 | 21 | 21 |
| 合计 | 278 | 276 |

### 营养名称自身的状态歧义

忽略 food_state 时，存在两个重复名称键，涉及四条记录；保留 `(名称, food_state)` 后，本数据集没有跨 record_id 的重复名称键。这里的名称包含 food_name 和声明 aliases。

| 同名键 | record_id | food_state | 来源条目 |
| --- | --- | --- | --- |
| 板栗 | china_cdc_fct_746 | raw | 中国疾控：栗子(鲜)[板栗]，[746](https://nlc.chinanutri.cn/fq/foodinfo/746.html) |
| 板栗 | china_cdc_fct_748 | cooked | 中国疾控：栗子(熟)[板栗]，[748](https://nlc.chinanutri.cn/fq/foodinfo/748.html) |
| 花生仁 | china_cdc_fct_763 | raw | 中国疾控：花生仁(生)，[763](https://nlc.chinanutri.cn/fq/foodinfo/763.html) |
| 花生仁 | china_cdc_fct_764 | cooked | 中国疾控：花生仁(炒)，[764](https://nlc.chinanutri.cn/fq/foodinfo/764.html) |

这四条的 source_id 均与该行 record_id 相同，source.version 均为原值“中国食物成分表在线条目，采集于 2026-11-13”。不能只凭“板栗”或“花生仁”选择其中一条。上述营养歧义与食品目录跨 food_id 歧义是不同维度，计数不能相加。

## 3. 可审查对照样例

以下都是审查样例，不是可导入的映射表。来源及原始生熟状态保留；目录栏只描述名称比较结果。

| 营养 record_id | food_name / food_state | 来源 | 目录核对与限制 |
| --- | --- | --- | --- |
| china_cdc_fct_405 | 番茄 / raw | 中国疾控，番茄[西红柿]，[405](https://nlc.chinanutri.cn/fq/foodinfo/405.html) | 番茄和别名西红柿均只碰到演示 food_tomato；不形成正式关联 |
| china_cdc_fct_452 | 小白菜 / raw | 中国疾控，小白菜，[452](https://nlc.chinanutri.cn/fq/foodinfo/452.html) | 只碰到演示 food_pakchoi；不可因目录别名“青菜”扩大到上海青 |
| china_cdc_fct_413 | 樱桃番茄 / raw | 中国疾控，樱桃番茄[小西红柿]，[413](https://nlc.chinanutri.cn/fq/foodinfo/413.html) | 圣女果、小西红柿亦未覆盖；不能用“番茄”子串归并 |
| china_cdc_fct_280 | 生大米 / raw | 中国疾控，稻米(均值)，[280](https://nlc.chinanutri.cn/fq/foodinfo/280.html) | main 未覆盖；旧草稿仅在显式别名“大米”相遇，仍非正式身份 |
| china_cdc_fct_287 | 米饭 / cooked | 中国疾控，米饭(蒸)(均值)，[287](https://nlc.chinanutri.cn/fq/foodinfo/287.html) | main/旧草稿均未覆盖；不可去掉状态或把米饭归到旧 food_rice |
| china_cdc_fct_978 | 鸡蛋 / raw | 中国疾控，蛋（鸡蛋，均值)，[978](https://nlc.chinanutri.cn/fq/foodinfo/978.html) | main 未覆盖，旧草稿有名称候选；不能替代熟鸡蛋记录 |
| usda_fdc_173424 | 全熟水煮鸡蛋 / cooked | USDA，Egg, whole, cooked, hard-boiled，[173424](https://fdc.nal.usda.gov/food-details/173424/nutrients) | 两份种子均未覆盖；水煮鸡蛋、白煮蛋不能强行映射到旧 food_egg |
| china_cdc_fct_916 | 牛奶 / packaged | 中国疾控，乳品（牛乳，均值)，[916](https://nlc.chinanutri.cn/fq/foodinfo/916.html) | main 未覆盖；旧草稿候选不证明品牌、SKU、标签和具体商品适用性 |
| china_cdc_fct_402 | 茄子 / raw | 中国疾控，茄子(均值)，[402](https://nlc.chinanutri.cn/fq/foodinfo/402.html) | 两份种子均未覆盖；main 旧营养文件另有 usda_fdc_169228/raw，不能按同名改写其 record_id |
| usda_fdc_169229 | 水煮茄子（无盐） / cooked | USDA，Eggplant, cooked, boiled, drained, without salt，[169229](https://fdc.nal.usda.gov/food-details/169229/nutrients) | 两份种子均未覆盖；不能去掉水煮、无盐限定后归成生茄子 |

上表各中国疾控记录 source_id 与 record_id 相同，source.version 原值均为“中国食物成分表在线条目，采集于 2026-11-13”；两条 USDA 记录 source_id 也与 record_id 相同，source.version 原值均为“SR Legacy 2018-04; FDC published 2019-04-01”。这是此批记录的取值，不是三种 ID 可以互换的规则。未抄录或重算营养数值。

目录演示标准名“上海青”在营养声明名称/别名中没有精确项；不能按营养条目的“油菜”等近似名称认领。旧草稿“薯片”“番茄炒蛋”也未命中；不按配料拆分认领营养记录。

## 4. ①②交接能力与最小必要调整

现有查询支持标准名、全局别名和当前家庭别名的并集；同 food_id 合并证据、不同 food_id 返回 ambiguous，失败独立于 unmatched。返回 food_id、食品/分类版本和匹配记录来源。①的 `vision/catalog.py` 已把结果保留为独立附加快照，不改原始视觉观察。这足够表达“目录查到了哪些身份候选”，不足以宣称这些候选已有适用的营养记录。

目录没有营养 record_id、food_state 或制法选择器，这在身份查询职责内并非实现缺陷。②本地目录的 `analysis/tools.py` 按原始标准名或显式别名精确查询；`graph.py` 再筛选 food_state 和显式 nutrition_record_id。其正式冻结资料路径的 `references.py` 还核对 food_id、生熟、品牌、SKU、部位等适用性。PR #32 的 NutritionIdentity/NutritionHit 则以营养 record_id 为候选身份，不提供食品 food_id；RAG 相似度不生成两种身份间的授权关系。

最小必要调整限定为后续交接规则和数据审查，不要求本批增表或重构接口：

1. **区分三个命名空间。** 目录候选用 `catalog_result.candidates[].food_id`；目录的 `evidence[].record_id` 是标准食品或别名记录主键，不是营养 ID；②选择器用 `nutrition_record_id`。禁止通用的“record_id”字段透传造成串用，也不把 source_id 当 food_id。
2. **复用现有交接证据。** 保留①原名和完整目录匹配快照；只有可信层确认的正式目录身份才进入已有 food_id 字段。营养候选单独保留 record_id、food_state、source 全对象和目录版本/指纹；沿用已有逐项确认及事实记录，不重复建表。演示种子只用于演示或测试，不能送入正式冻结资料视图冒充授权身份。
3. **保留双重选择边界。** 目录唯一命中不自动选择营养记录；目录歧义/未匹配/查询失败以及营养状态未知/多记录/资料不适用分别保留。显式选择某个 nutrition_record_id 仍需②核对其 food_name/别名、状态及既有适用性，不能绕过固定视图校验。
4. **先审核真实目录覆盖。** 278 条资料不直接变成 278 个 food_id，也不把营养别名直接发布成全局或家庭别名。主线示例的 276 条名称缺口与旧草稿的 272 条缺口供后续分批审查；生熟/品牌/制法是否共享食品身份需要独立决定，不在本报告认领。存在已审核真实目录时，应使用其固定版本另跑比较；当前真实库数据、家庭别名及正式关联覆盖均未知。
5. **注意名称规范化差异。** 当前目录规范化查询，②本地工具按声明字符串相等。可信交接可同时保留原查询和目录返回的标准名，但名称改写不能被当作身份授权；本批 2 条精确候选在原始字符串口径下也成立，统计不依赖模糊纠正。

现阶段不需要给目录查询新增 nutrition_record_id 字段或营养算法。本次未发现可凭这批只读数据证明的目录代码缺陷，故只交报告；真实入口、资料授权和数据库验证未执行，也不宣称已有完整生产闭环。

## 5. 离线复核方法

全过程仅用 git show 读取指定提交、Python 标准库解析 JSON/CSV 和当前目录规范化算法。以下核心复算片段不连接数据库、不导入数据、不输出映射文件；在持有这两个提交的本地仓库执行。所有环境/临时目录仍须设置到 F:/smart_yolo 下，禁用字节码缓存。

```python
import csv, io, json, subprocess, unicodedata
from collections import Counter, defaultdict

MAIN = "2c628462feddc4f9846c018a9350a69371a9c792"
PR32 = "d626700fd18cab4f34294c4dcd81bd85533754e5"
def read(rev, path):
    return subprocess.check_output(["git", "show", rev + ":" + path])
def norm(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())

records = json.loads(read(PR32, "apps/agents/data/nutrition/fridge-common.catalog.json"))["nutrition"]
sources = list(csv.DictReader(io.StringIO(read(PR32,
    "apps/agents/data/nutrition/fridge-common.sources.csv").decode("utf-8-sig"))))
seed = json.loads(read(MAIN, "apps/backend/docs/catalog/seed.draft.json"))
index = defaultdict(set)
for food in seed["foods"]:
    index[norm(food["name"])].add(food["food_id"])
for alias in seed["aliases"]:
    index[norm(alias["name"])].add(alias["food_id"])
counts = Counter()
for record in records:
    tokens = [record["food_name"], *record["aliases"]]
    hits = set().union(*(index.get(norm(t), set()) for t in tokens))
    counts["unique_name_candidate" if len(hits) == 1 else
           "ambiguous" if hits else "uncovered"] += 1
assert dict(counts) == {"uncovered": 276, "unique_name_candidate": 2}
assert len(records) == len({r["record_id"] for r in records}) == 278
by_id = {r["record_id"]: r for r in sources}
assert len(sources) == len(by_id) == 278
assert set(by_id) == {r["record_id"] for r in records}
for r in records:
    s = by_id[r["record_id"]]
    assert (r["food_name"], r["food_state"], r["source"]["url"], r["source"]["version"]) == (
        s["food_name"], s["food_state"], s["source_url"], s["source_version"])
assert Counter(r["food_state"] for r in records) == {"raw": 195, "cooked": 45, "packaged": 38}
print(counts)
```

本批已执行上述数据集合/来源一致性检查、四组覆盖计算、跨状态歧义检查及差异检查；没有运行营养算法测试、真实 API、数据库迁移或真实写库，因为本批仅交只读核对报告。
