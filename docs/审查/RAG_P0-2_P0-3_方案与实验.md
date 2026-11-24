# P0-2 / P0-3 解决方案：嵌入文本与重排（含实验结果）

日期：2026-11-23　前置：[RAG 检索质量评估与改进方案](RAG检索质量评估与改进方案.md)
实验脚本：[`apps/RAG/eval/bakeoff.py`](../../apps/RAG/eval/bakeoff.py)、[`apps/RAG/eval/gate_probe.py`](../../apps/RAG/eval/gate_probe.py)

---

## 一、结论（先看这两条）

**P0-3（嵌入文本）：已定案，改成"可读句"，有实测支撑。**
把向量化文本从「整份菜谱 JSON」换成「菜名＋菜系＋口味＋主料」的一句话，
在 605 条语料、24 条 golden 问题上：`hit@1` 21/24 → **24/24**，`MRR` 0.9306 → **1.0000**，
且**没有任何一条变差**。上一份报告里点名的 near-miss（"白灼菜心"排第 3）正是被这条修复的。

**P0-2（重排）：需要，但不是用来"修排序"——是用来做"能不能拒答"。**
因为 P0-3 修完后 `hit@1` 已经饱和，重排在排序上**没有任何可回收空间**（实测 24/24 → 24/24）。
它的真正价值是给出一个**可分离的相关度分数**：

| 分数来源 | 可回答问题 | 库外问题 | 可分性 |
| --- | --- | --- | --- |
| 余弦相似度 | top1 0.62–0.85 | top1 0.41–0.70 | ❌ 区间重叠，无法切分 |
| **rerank 分数** | top1 **0.162–0.796**（中位 0.389） | top1 **0.133–0.172**（中位 0.145） | ✅ 8/8 库外全部低于 0.18 |

所以正确的做法是：**两阶段检索 + 把闸门架在 rerank 分数上**，而不是加个 `min_score` 卡余弦。
这也正是调研到的四个高星项目的共同做法。

---

## 二、调研：1k+ star 项目怎么做

菜谱域本身没有高星专用 RAG 项目（`recipe rag` 类检索在 GitHub 上无 800+ star 命中），
但它们的语料与菜谱同构——**大量短结构化条目**（FAQ、工单、文档块、题库、商品卡）。
以下四个项目的处理方式可以直接照搬。

| 项目 | stars | 索引侧 | 检索侧 | 阈值/重排怎么用 |
| --- | --- | --- | --- | --- |
| [Dify](https://github.com/langgenius/dify) | 161k | 分块后可启用 Q&A 模式 | `top_k` 默认 4；两种 rerank 模式：`RERANKING_MODEL`（交叉编码器）或 `WEIGHTED_SCORE`（`vector_weight`＋`keyword_weight`） | `score_threshold` 作用在 **rerank 分数**（`result.score >= score_threshold`）→ 再排序 → 截断 `top_n` |
| [RAGFlow](https://github.com/infiniflow/ragflow) | 94k | `parser_config` 里有 `auto_keywords`、`auto_questions`——自动生成关键词/问题**是可配置的索引步骤**，不是运行时临时算 | `vector_similarity_weight`＋`keywords_similarity_weight`，**两者之和必须为 1** | 相似度阈值作用在融合分 |
| [QAnything](https://github.com/netease-youdao/QAnything) | 13k | — | BM25＋embedding 混合召回 | **两阶段默认开启**；README 明写"只用一阶段向量检索，数据量一大就会退化；加二阶段重排后稳定提升，数据越多越明显" |
| [Langchain-Chatchat](https://github.com/chatchat-space/Langchain-Chatchat) | 35k | — | `VECTOR_SEARCH_TOP_K: 3` | `SCORE_THRESHOLD: 2.0`——这个量纲明显是 **reranker logit**，不是 0–1 的余弦 |

代码位置（可核对）：
Dify [rerank_model.py](https://github.com/langgenius/dify/blob/317279e2c8ced526b71b87d09fd15dbe2cbb081f/api/core/rag/rerank/rerank_model.py) ·
Dify [data_post_processor.py](https://github.com/langgenius/dify/blob/317279e2c8ced526b71b87d09fd15dbe2cbb081f/api/core/rag/data_post_processor/data_post_processor.py) ·
Dify [dataset_retrieval.py](https://github.com/langgenius/dify/blob/317279e2c8ced526b71b87d09fd15dbe2cbb081f/api/core/rag/retrieval/dataset_retrieval.py) ·
RAGFlow [similarity_weight.go](https://github.com/infiniflow/ragflow/blob/eb6c95bb66d9e6635cfda7c6cc96158d42c10eb1/internal/service/similarity_weight.go) ·
RAGFlow [parser_config.go](https://github.com/infiniflow/ragflow/blob/eb6c95bb66d9e6635cfda7c6cc96158d42c10eb1/internal/common/parser_config.go) ·
Chatchat [settings.py](https://github.com/chatchat-space/Langchain-Chatchat/blob/49165d6af4438aa7e8a1f71ce276db55f4405151/libs/chatchat-server/chatchat/settings.py)

**共性四条**：

1. **索引侧喂给人看的一句话**，不是序列化的对象结构；要保留全文就靠 parent/child 关系，而不是把全文塞进向量。
2. **先多召回再重排**（two-stage）。没有一家是"一次向量取 top5 就完事"。
3. **相关度闸门架在重排分上**。Chatchat 的 `SCORE_THRESHOLD: 2.0` 就是这条的直接证据。
4. **混合检索是标配**，且权重显式可配（RAGFlow 甚至校验两者之和为 1）。

---

## 三、实验一：嵌入文本横向对比（P0-3）

**方法**：只改"喂给 embedding 的文本"这一个变量。同一个 `text-embedding-v4`、同一批 605 条语料、
同一批 24 条 golden 问题，对全部 605 条候选打分排序。因为生产用的是 `FLAT` 精确检索，
这里用 numpy 精确余弦与线上等价。

| 变体 | hit@1 | hit@5 | MRR | 可回答 top1 余弦 | 库外 top1 余弦 |
| --- | --- | --- | --- | --- | --- |
| `json`（**现状**：整份菜谱 JSON） | 21/24 | 24/24 | 0.9306 | 0.769 | 0.528 |
| **`card`（可读句，步骤不入向量）** | **24/24** | **24/24** | **1.0000** | 0.769 | 0.498 |
| `card_step`（可读句＋前两步） | 23/24 | 23/24 | 0.9601 | 0.785 | 0.518 |
| `material_only`（只有菜名/菜系/口味/主料） | 23/24 | 24/24 | 0.9792 | 0.769 | 0.501 |
| `qa_concat`（3 个生成问句拼成一段） | 20/24 | 24/24 | 0.9167 | 0.765 | 0.496 |
| `qa`（3 个生成问句，多向量取最大） | 20/24 | 23/24 | 0.8958 | 0.872 | 0.580 |
| `hybrid card+qa` | 21/24 | 24/24 | 0.9236 | 0.878 | 0.580 |
| `card` + gte-rerank-v2(top20) | 24/24 | 24/24 | 1.0000 | — | — |
| `hybrid card+qa` + gte-rerank-v2(top20) | 21/24 | 24/24 | 0.9236 | — | — |

**逐条变化**（`json` → `card`，只有 3 条动了，全部是改善）：

| 用例 | 类型 | json 排名 | card 排名 |
| --- | --- | --- | --- |
| q03 | constraint | 2 | 1 |
| q06 | dish | 2 | 1 |
| q15 | constraint | **3** | **1** |

q15 就是上一份报告里"白灼菜心被蚝油生菜挤到第 3"的那条。**根因是嵌入文本，不是重排。**

**三条可直接落地的判断**：

1. ✅ **改成 `card`**：满分且零回归，是最省的一步。
2. ❌ **不要生成问句做多向量**。它是 Dify/RAGFlow 索引侧的标准能力（`auto_questions`），
   但在我们这个语料上**没赢**（20–21/24 反而低于现状 21，远低于 card 的 24），
   代价却是 1803 次 embedding＋每道菜 3 句生成与后续维护。**否决**。
   注意它把"可回答/库外"的余弦一起抬高（0.872 / 0.580），区分度只微增——典型的高成本低收益。
3. ❌ **不要把步骤放进向量**（`card_step` 23/24、MRR 0.960）。这验证了原判断：
   步骤里的操作动词稀释了菜名与主料的语义。

---

## 四、实验二：重排到底解决什么（P0-2）

**排序上已经饱和。** `card` 的 `hit@1` 是 24/24，加上 gte-rerank-v2 仍是 24/24——
不是因为重排没用，而是**这个指标没有空间了**。`hybrid card+qa` 加重排甚至回落到 21/24
（把问句文本当文档送去重排会掉分）。所以：**别指望重排来修 top1。**

**它真正的用处在闸门。** 把 `card` 的 top-20 候选送 `gte-rerank-v2`，取最高分：

| 集合 | rerank top1 分数 | 观察 |
| --- | --- | --- |
| 可回答 24 条 | min 0.1622、p25 0.2806、中位 0.3893、max 0.7961 | 只有 1 条低于 0.19 |
| 库外 8 条 | min 0.1326、中位 0.1452、**max 0.1719** | **全部低于 0.18** |

阈值扫描（`可回答保留 / 库外拒绝`）：

| 阈值 | 可回答保留 | 库外拒绝 |
| --- | --- | --- |
| 0.30 | 17/24 | 8/8 |
| 0.20 | 22/24 | 8/8 |
| **0.19** | **23/24** | **8/8** |
| 0.18 | 23/24 | 8/8 |

对比第一份报告的结论——**余弦在 0.41–0.70 处完全重叠、物理上不可分**：
换到 rerank 分数后出现了清晰的空档（库外最高 0.172 < 可回答最低 0.162 之上几乎全体）。
**这是 P0-1「永远返回 5 条」唯一可靠的解法，也顺带证明了 P0-2 该以什么形态落地。**

⚠️ 必须说清的分寸：8 条库外样本太少，0.1719 与 0.1986 之间只有 0.027 的间隔。
**0.19 是这一批数据上的最优值，不是可以写死的常数。** 落地取 0.20 + 可配置，
并把库外探针扩到 ≥40 条再定稿。

---

## 五、落地方案

### 5.1 P0-3：嵌入文本改造（先做，独立可回滚）

**改什么**

`recipe_rag/models.py` 的 `Recipe.embedding_text()` 不再序列化整个对象，改为生成检索卡：

```
菜名：火腿番茄蛋三明治；菜系：浙菜；口味：咸/鲜/蒜香；主料：吐司、火腿、鸡蛋、番茄、沙拉酱
```

- 主料取**前 8 项**（实测这样最好；全量主料 23/24，略差且长度不稳）
- **步骤不进向量**
- `document` / `recipe` 字段照旧存全量 JSON，API 返回的上下文不变 —— 只改"用来算向量的文本"

**必须新建集合**

`embedding_profile` 由 `text_format` 参与哈希（`config.py:70`），改文本格式就换了 profile；
`RecipeStore.ensure_schema` 会以 `MILVUS_SCHEMA_CONFLICT` 拒绝复用旧集合（`store.py:63-67`）。所以：

1. 新建 `af_recipes_v2`，保持 `FLAT` + `COSINE`、维度 1024 不变
2. 重索引 605 条（约 61 次 embedding 调用，成本可忽略）
3. 切 `RAG_RECIPE_COLLECTION=af_recipes_v2`
4. **保留 `af_recipes_v1` 不动**，作为回滚点

**验收**

- `python eval/bakeoff.py eval` 的 `card` 行：`hit@1 = 24/24`、`MRR = 1.0000`
- `python eval/score_ragas.py` 的 `context_precision` 与 `answer_correctness` 不降

**风险**：低。纯索引侧变更，接口契约不变；回滚只是把环境变量改回 `v1`。

### 5.2 P0-2：两阶段检索 + rerank 闸门

**改什么**（`recipe_rag/store.py` 与 `service.py`）

```
查询向量 → 向量召回 top-20 → gte-rerank-v2 重排 → 排序 → 闸门 → 取 top_k
```

1. 召回深度 `recall_k = 20`（可配；当前 `top_k=5` 只召回 5，没有重排余地）
2. 重排走百炼 `text-rerank`（`gte-rerank-v2`，已验证可用），单次 20 个文档
3. **闸门作用在 rerank 分数上**：最高分 < `min_relevance`（默认 **0.20**）→ 返回**空 items**
4. 空结果语义要显式：`SearchData` 增加 `retrieval: {recall_k, reranked, top_score, threshold}`，
   ④ 拿到空列表时走「库里没有 → 说明缺口 + 给补料/放宽条件的选择」，而不是硬凑
5. `SearchRequest` 增 `min_relevance: float | None`（`None` = 用服务端默认），
   `adapters.py:138` 透传（现在连 `min_score` 都不发，这是 P0-1 的一半原因）
6. **降级路径（必须有）**：rerank 超时（3s）或报错 → 记 warning、退回纯向量、**不做闸门**。
   不能因为外部服务抖动把召回打成全空。

**代价**：每次查询多一次重排调用（20 文档），延迟约 +100–300ms；需纳入 ④ 的超时预算。

**验收**

- 库外 8 条全部返回空（现为 8/8 返回 5 条）
- `score_ragas.py`：`context_precision` 提升或持平，`context_recall` 不降
- P95 检索延迟增量 < 300ms；rerank 不可用时功能不中断

**风险**

- **阈值过拟合**：8 条库外样本撑不起 0.19 这种精度。先 0.20、写成可配、扩样本后再定稿。
- **阈值与 embedding 版本强绑定**：换模型或 revision 会让分数整体平移。把阈值和
  `embedding_profile` 一起写进集合 properties，换 profile 必须重跑校准。
- **数据外发**：菜谱文本会发给百炼重排接口。embedding 已经外发，属同一合规范围，但要在
  部署文档里明确写一笔。

### 5.3 顺序与理由

先 **5.1** 再 **5.2**，不要并行：

- 5.1 单独就能把 `hit@1` 打到满分，且不引入任何外部调用，是最小回滚单元；
- 5.2 的阈值校准必须建立在 5.1 的分数分布上——换文本格式会改变候选集与分数，先做重排等于给旧文本做无效调参。

---

## 六、明确不做的事

| 方案 | 判定 | 依据 |
| --- | --- | --- |
| 生成问句做多向量索引 | ❌ 否决 | hit@1 20–21/24，低于 `card` 的 24/24；需 1803 次 embedding + 持续维护 |
| 步骤放进向量 | ❌ 否决 | `card_step` 23/24、MRR 0.960，低于 `card` |
| 用余弦相似度做闸门 | ❌ 否决 | 库内/库外区间重叠（0.62–0.85 vs 0.41–0.70），物理上不可分 |
| 混合检索（BM25＋向量） | ⏸ 延后 | 本次未测；605 条下收益不确定，等语料过 5k 或专名类查询占比上升再评估 |
| `FLAT` 换 `HNSW` | ⏸ 延后 | 605 条暴力检索完全够，上云后再做（见前一份报告 P2-1） |

---

## 七、复现

```powershell
cd AgentFridge/apps/RAG
uv venv .venv-eval --python .venv/Scripts/python.exe
uv pip install --python .venv-eval/Scripts/python.exe -r eval/requirements-eval.txt

.venv-eval/Scripts/python.exe eval/bakeoff.py questions   # 每菜谱生成 3 个问句（一次性，已有缓存则跳过）
.venv-eval/Scripts/python.exe eval/bakeoff.py embed       # 各变体向量（缓存 data/eval/variant_vectors.npz）
.venv-eval/Scripts/python.exe eval/bakeoff.py eval        # 横向对比 + 重排
.venv-eval/Scripts/python.exe eval/gate_probe.py          # 逐条排名变化 + 闸门阈值扫描
```

产物落在 `data/eval/`（已 gitignore）：`variant_vectors.npz`、`recipe_questions.json`、
`bakeoff_results.json`、`gate_probe.json`。整套实验的模型成本在个位数元级别。

---

## 八、本次变更

| 路径 | 性质 |
| --- | --- |
| `apps/RAG/eval/bakeoff.py` | 新增，嵌入文本变体对比 + 重排评估 |
| `apps/RAG/eval/gate_probe.py` | 新增，逐条排名变化 + rerank 闸门阈值扫描 |
| 本文件 | 新增 |

未改动任何生产代码。`Recipe.embedding_text()` 与 `store.search` 的修改按
[CONTRIBUTING](../../CONTRIBUTING.md) 另开分支提交；换集合名涉及数据库安排，按
[apps/RAG/README.md](../../apps/RAG/README.md) 的约定需先与 A 确认后再执行。

---

## 九、实施记录（2026-11-23，已在分支 `feat/rag-embedding-card-and-rerank-gate` 落地）

### 改了什么

| 文件 | 改动 |
| --- | --- |
| `recipe_rag/models.py` | 新增 `Recipe.search_card()`（检索卡模板）；`embedding_text()` 改为返回检索卡；新增 `RetrievalInfo`；`SearchRequest` 增 `min_relevance`；`SearchData` 增 `retrieval` |
| `recipe_rag/config.py` | `embedding_profile` 的文本格式 `recipe-json-v1` → `recipe-card-v1`；默认集合 `af_recipes_v1` → `af_recipes_v2`；新增 `recall_k`(20)、`min_relevance`(0.20)、`rerank_model`、`rerank_url`、`rerank_timeout`(3s) 并校验重排域名必须为百炼官方域 |
| `recipe_rag/rerank.py` | 新增，百炼 `text-rerank` 客户端。不做重试：超时即降级，避免把检索拖成失败 |
| `recipe_rag/store.py` | `search()` 增可选 `limit`，用于把召回深度与 `top_k` 解耦 |
| `recipe_rag/service.py` | 两阶段检索：召回 `recall_k` → 重排 → 闸门 → 截断 `top_k`；重排失败降级为纯向量且不施加闸门 |
| `recipe_rag/reindex.py` | 新增 `reindex --from <旧集合>`：逐条重算向量、按主键 upsert，文档原样复制 |
| `recipe_rag/regional.py` | 长度守卫改为量菜谱 JSON 本体（检索卡恒短，原守卫已失效） |
| `apps/agents/.../orchestration/meal.py` | `RecipeSearchData` 增可选 `retrieval`，兼容新增响应字段（DTO 为 `extra=forbid`，不加会 422） |
| `apps/RAG/.env.example`、`apps/RAG/.env` | 集合切 v2，新增重排四项 |
| `apps/RAG/README.md`、`apps/agents/agent2/菜谱RAG接入方式.md` | 补检索卡、两阶段、闸门语义与 `items` 顺序约定 |
| `apps/RAG/eval/` | 新增 `verify_live.py`（端到端验收，无判官成本）；`bakeoff.py` 的 `json` 变体改为显式构造旧格式，`card` 变体直接调用生产方法防止漂移 |

### 验证记录

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| RAG 离线用例 | `python -m pytest -q --basetemp data/pytest_local`（RAG 目录） | **29 passed, 1 skipped**（跳过为需 Docker 的服务器用例） |
| agents 用例 | `.venv\Scripts\python.exe -m pytest -q --basetemp .local\pytest-rag-change` | **586 passed, 3 skipped** |
| 数据迁移 | `python -m recipe_rag reindex --from af_recipes_v1` | 605 行迁入 `af_recipes_v2`，`rows_in_target=605` |
| 端到端验收 | `eval/verify_live.py` | **hit@1 24/24、MRR 1.0000**；库外 8/8 被拒；可回答被误拒 2/24；重排降级 0/24 |
| 实机抽查 | `python -m recipe_rag search "术后流食只能吃糊状食物"` | `items: []`、`rejected: true`、`top_score 0.107` |

阈值 0.20 的代价已实测：**可回答问题被误拒 2/24（8.3%）**，对应 top1 分数 0.1622 与 0.1986。
0.19 或 0.18 可把误拒降到 1/24，但距库外最高分 0.1719 只剩 0.008–0.018 余量。
**保持 0.20，先把库外探针扩到 ≥40 条再校准**——这是文档里写下的待办，不是已解决项。

### 残余与后续

- `af_recipes_v1` 保留未删，作为回滚点；确认后再单独清理（连同 `data/vectors/<旧 profile>/` 缓存）。
- 阈值与 `embedding_profile` 绑定；更换 embedding 模型或 revision 必须重跑闸门校准。
- 未执行：`ruff`（RAG 无 lint 配置）、云端 Milvus 迁移、AgentArts 发布后的真实联调。
- `apps/RAG/docs/knowledge-schema-v0.1.md` 里的 `af_recipes_v1` 属历史保留文档，未改动。
- AOCI 索引需在合并后按 `AgentFridge/AGENTS.md` 维护。
