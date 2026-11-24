# RAG 检索质量评估与改进方案

日期：2026-11-23　范围：`AgentFridge/apps/RAG`（`af_recipes_v1`，605 条菜谱）　评估人：A 侧审查

用 RAGas 对**当前运行链路**做一次抽样测量，并给出按影响排序的改进方案。抽样 24 条，不做全库遍历。
可复现的评估脚本见 [`apps/RAG/eval/`](../../apps/RAG/eval/README.md)。

---

## 一、结论先行

1. **检索本身不是瓶颈，召回已经饱和。** `context_recall = 1.000`、`hit@5 = 24/24`、`MRR = 0.951`。
   源菜谱几乎总在 top-5 里。
2. **真正的三个短板都在"有 5 条就返回 5 条"这条链路上**：
   - 没有相关度闸门（`min_score` 默认 `-1`，等于永不过滤），库里没有答案也照样返回 5 条；
   - 没有重排（纯稠密 FLAT/COSINE，top1 与 top5 的余弦只差 0.136 中位数，排序信息量很低）；
   - 向量化文本是整份菜谱 JSON（含全部步骤），自然语言问句对上结构化 JSON，语义被步骤稀释。
3. **约束类问句系统性劣化，而这正是 ④ 的主力用法。** 相对"报菜名"这一类：
   faithfulness 0.950 → 0.849，answer_relevancy 0.882 → 0.757，answer_correctness 0.858 → 0.718。
4. **语料侧有两个可量化隐患**：源站集中（`zuocaicai` 占 69%）、口味标签长尾几乎为空
   （`bitter` 3 条、`smoky` 4 条），一按 `preference` 过滤就可能零结果且无兜底。

当前分数（24 条，`deepseek-flash` 判官 + 百炼 `text-embedding-v4`）：

| 指标 | 全部 | 报菜名 (12) | 只给约束 (12) |
| --- | --- | --- | --- |
| faithfulness | 0.899 ±0.057 | 0.950 | 0.849 |
| answer_relevancy | 0.819 ±0.050 | 0.882 | 0.757 |
| context_precision | 0.938 ±0.068 | 0.958 | 0.917 |
| context_recall | 1.000 | 1.000 | 1.000 |
| answer_correctness | 0.788 ±0.065 (n=22) | 0.858 | 0.718 |
| semantic_similarity | 0.877 ±0.022 | 0.892 | 0.863 |
| hit@5 / MRR | 24/24 · 0.951 | 12/12 · 0.958 | 12/12 · 0.944 |

---

## 二、评估口径与局限

**测的是什么**：golden 问题 → 同一百炼 profile 向量化 → `RecipeStore.search`（与
`/v1/recipes/search` 同一条代码路径）→ 按 agent adapter 的方式渲染 top-5 → 同一 DeepSeek 模型生成答案
→ RAGas 打分。所以分数变化能归因到检索或生成，而不是夹具差异。

**必须一起读的局限**（否则会误判成"质量很好"）：

| 局限 | 影响 |
| --- | --- |
| 问题与参考答案都由源菜谱生成 | 与仓库文本共享词汇，`hit@5` 是**上界**，不是线上分布 |
| 样本 24 条 | faithfulness 95% CI ≈ ±0.06；小于 0.05 的差异不能当结论 |
| 判官与生成同源（都是 `deepseek-flash`） | 存在自偏好偏差，绝对值只能横向看，不能当人工评测 |
| 语料仅覆盖中文家常菜 | 库外问题（低 GI、无麸质、术后流食）只能靠 `negative_probe.py` 观测，不进 RAGas |

因此本报告只把两件事当结论：**类间差距（约束类 vs 报菜名）**和**库内/库外分数区间不可分**。
这两项在判官偏差下也成立。

---

## 三、链路事实（代码证据）

| 事实 | 位置 |
| --- | --- |
| 检索入口 `POST /v1/recipes/search`，鉴权后直接调 service | `recipe_rag/api.py:84` |
| 查询先过 embedding cache，再进 store | `recipe_rag/service.py:28` |
| 索引 `FLAT` + `COSINE`，`limit=top_k`，无重排 | `recipe_rag/store.py:59`、`store.py:102` |
| 过滤只有 `embedding_profile` / `cuisine` / `preference`，**没有分数假设** | `recipe_rag/store.py:94-99` |
| 分数过滤存在，但 `min_score` 默认 `-1.0`，恒真 | `recipe_rag/models.py:110`、`store.py:107` |
| 向量化文本 = 整份 `Recipe` 的紧凑 JSON（含全部步骤） | `recipe_rag/models.py:54-55` |
| 智能体适配器只发 `query`/`top_k`/`cuisine`/`preference`，**从不下发 `min_score`** | `apps/agents/src/fridge_agents/orchestration/transport/adapters.py:138` |
| 另有一套本地检索实现，`min_score` 默认 0.3 | `apps/agents/src/fridge_agents/analysis/rag/retriever.py:41` |

**库外探针**（8 条库外问题，纯检索、零 LLM 成本）：

| 集合 | 返回条数 | top1 余弦 均值 / 最低 | 全部命中余弦 p50 / 最高 |
| --- | --- | --- | --- |
| 库外问题 (8) | 恒为 5 | 0.53 / 0.41 | 0.49 / 0.70 |
| 库内对照 (3) | 恒为 5 | 0.66 / 0.62 | 0.62 / 0.69 |

（两次独立运行的同一条问句余弦会漂 0.01 量级：`service.py:29` 对查询用 `cache=False`，
百炼 embedding 对同一输入不保证逐位一致。所以这张表只看区间，不要看末位小数。）

结论：**库外与库内的分数区间重叠**，单一阈值无法干净切分——这是"加个 `min_score` 就完事"不成立的证据。
同时 `top` 与 `第 5 条` 的余弦差中位数只有 0.136（最小 0.023），第 5 条余弦 >0.6 的有 22/24，
说明"5 条都很像"，而"很像"不等于"都有用"。

---

## 四、语料体检（`probe_store.py`）

| 项 | 值 | 判读 |
| --- | --- | --- |
| 条数 / 菜系 | 605 / 14 | 规模对 MVP 够，菜系分布尚可 |
| 完全重复（菜名） / （菜名+材料） | 0 / 0 | 去重做得干净 |
| 来源集中度 | `zuocaicai` 417、`aichaxun` 185、`howtocook` 3 | **单一来源 69%**，做法与口味同质化风险 |
| 缺 `preference` / 缺 `cuisine` | 24 / 3 | 4% 记录无法被口味过滤命中 |
| 口味长尾 | `bitter` 3、`smoky` 4、`garlicky` 25 | 按这些标签过滤会大面积零结果 |
| 每菜步骤 / 材料 | 均值 9.55 / 9.7 步 | 单条菜谱信息量正常 |
| `embedding_text` 字节 | p50 1204、p90 2239、max 4470，>2000 有 114 条 | 向量文本偏长，**步骤动词稀释菜名与主料语义** |
| 渲染后单条上下文 | p50 972 B；top-5 合计 p50 1634 字符 ≈ 1k token | 上下文成本可接受，闸门加上后还能省 |

---

## 五、问题清单

### P0 — 直接影响回答正确性

**P0-1　没有相关度闸门，也不存在"没有答案"这个状态。**
`min_score` 默认 `-1`，适配器又不下发。库外问题照样返回 5 条并进入生成，模型只能靠提示词自律。
证据：库外 8 条全部 `hits=5`；top1 最低 0.417。
后果：④ 会把检索噪音当候选菜谱排序，缺料/无解判断被污染。

**P0-2　没有重排，排序信息量极低。**
纯稠密 `FLAT/COSINE`，top1 与第 5 条余弦差中位数 0.136。同类做法互相挤占：
`q15`（"绿叶菜快速焯水 + 咸鲜蒜香料汁"）正确答案"白灼菜心"排第 3，top1 是"蚝油生菜"，
该条 `context_precision` 只有 0.333、faithfulness 0.667。
证据：`context_precision` 有 2 条 <0.5；MRR 0.951 说明排序还有约 5% 的可回收空间。

**P0-3　向量化文本是整份 JSON。**
`Recipe.embedding_text()` 输出 `{"cuisine":...,"materials":[...],"name":...,"step":[...]}`，
最长 4470 字节。用户问句是自然语言，向量化对象却是带标点与结构符的 JSON，且步骤占了大半篇幅。
这是"召回还行、排序不行"的结构性原因之一。

### P1 — 影响体验与可维护性

**P1-1　约束类问句缺查询理解。** 不知菜名的问句要同时命中食材、口味、做法三类线索，
单条 query 的向量表达不了这种"与"关系。证据见第一节类间差距。

> **补充（2026-11-23，已实测并定案）**　P0-2 与 P0-3 已完成对照实验，
> 见 [P0-2 / P0-3 解决方案与实验](RAG_P0-2_P0-3_方案与实验.md)。两条要点：
> ① 嵌入文本改为"菜名＋菜系＋口味＋主料"的可读句后，`hit@1` 21/24 → **24/24**、`MRR` 0.9306 → **1.0000**，
> 本文点名的 q15 near-miss 正是被这条修复；② 重排在排序上**无可回收空间**（已饱和），
> 真正价值是给出可分离的拒答分数（rerank top1：库外 ≤0.172，可回答 23/24 ≥0.19），
> 余弦分数做不到这一点。下文 1.2 / 1.3 的验收标准以该实验为准。

**P1-2　标签长尾与来源单一。** 见第四节。短期靠兜底，长期靠补语料。

**P1-3　没有回归基线。** 这是本次第一次量化，之前无 `ragas` 依赖、无 golden 集、无门槛。
任何检索改动都无法证明是改进还是退化。

**P1-4　双套检索实现并存。** `recipe_rag`（生产、Milvus）与 `analysis/rag/retriever.py`
（本地索引、`min_score=0.3`）语义不同，容易改错一侧。

### P2 — 上云与规模化

**P2-1** `FLAT` 全量暴力检索。605 条无所谓，上云后数量级变化时是硬瓶颈。
**P2-2** `RAG_NUTRITION_COLLECTION` 未在 `.env` 出现（实际存在 `RAG_MEAL_COLLECTION`/`RAG_HEALTH_COLLECTION`），
配置键命名与实际部署存在漂移，迁移时容易踩空。
**P2-3** 查询向量不缓存且不逐位稳定：`service.py:29` 传 `cache=False`，同一问句两次运行的余弦漂 ~0.01。
在 605 条规模无感，但会让"分数阈值"这类整数化判断在边界上抖动，1.1 落阈值时要留死区。

---

## 六、改进方案

原则：先改"配置与数据"（改动小、可回滚、能立刻量到），再改"架构"。每一批都跑同一个 24 条基线对比，
**验收标准写在方案里，不写在事后报告里**。

### 批次一：本周，不动架构，只收紧链路

| # | 改什么 | 为什么 | 验收 |
| --- | --- | --- | --- |
| 1.1 | service 在 `items` 为空时返回显式空结果，④ 走"库里没有"分支（**闸门条件不再用余弦，改用 1.3 的 rerank 分数**，因为余弦区间重叠、0.55 会同时误杀和漏放） | P0-1。当前永远返回 5 条，库外问题没有任何出口 | 库外 8 条全拒；库内 `hit@5` 仍 24/24、`context_recall` 仍 1.0 |
| 1.2 | `Recipe.embedding_text()` 改为可读句：菜名 + 菜系 + 口味 + 主料（前 8 项）；**步骤不进向量**，全量 JSON 仍作为上下文返回 | P0-3。让问句与向量文本处于同一语义空间 | **已实测**：`hit@1` 21/24 → 24/24，`MRR` 0.9306 → 1.0000，零回归 |
| 1.3 | 两阶段：向量取 top-20 → `gte-rerank-v2` → 排序；**闸门架在 rerank 分数上**（默认 0.20），低于则返回空 | P0-2 的落点不是修排序（已饱和），而是给出可分离的拒答分数 | 库外 8 条全拒；`context_precision` 不降；P95 延迟增量 <300ms |
| 1.4 | 生成侧提示词与 ④ 的消费方式对齐：明确"检索为空/分数低时不许编"的判定 | P0-1 的另一半在生成侧 | `faithfulness` ≥0.93；刻意喂空上下文时能稳定拒答 |

⚠️ 1.2 会改变 `embedding_profile`，`store.ensure_schema` 会以 `MILVUS_SCHEMA_CONFLICT` 拒绝复用旧集合
（`store.py:63-67`）。**必须新建集合（如 `af_recipes_v2`）并重新索引 605 条**，同步 `RAG_RECIPE_COLLECTION`
与接口文档回执字段。按 [apps/RAG/README.md](../../apps/RAG/README.md) 的约定，数据库/接口改动须先告知 A 再动代码。

### 批次二：两周，改检索结构

| # | 改什么 | 为什么 | 验收 |
| --- | --- | --- | --- |
| 2.1 | 约束类问句做查询拆解：食材 / 口味 / 做法各检索一次，用 RRF 融合 | P1-1。类间差距 0.849 vs 0.950 | 约束类子集 `answer_correctness` ≥0.80（现 0.718） |
| 2.2 | 稠密 + 稀疏混合：Milvus 3.x 内置 BM25/full-text，或对菜名/主料建标量字段做精确匹配加分 | P1-1。专有名词（菜名、食材别名）靠字面更稳 | 含专名的问句 `hit@5` 不降、`MRR` 升 |
| 2.3 | 语料补齐：长尾口味（`bitter`/`smoky`/`garlicky`）、缺 `preference` 的 24 条、引入第二/第三来源降低 69% 集中度 | P1-2 | 每个口味标签 ≥30 条；单一来源占比 <50%；抽 30 条人工核对标签一致性 |
| 2.4 | 把余弦分数映射成可解释的相关度档位（高/中/低），供 ④ 排序与"缺料/无解"判断使用 | P0-1、P0-2 的长期形态 | ④ 的候选排序与人工判断一致率抽样 ≥80% |

### 批次三：上云前

| # | 改什么 | 为什么 |
| --- | --- | --- |
| 3.1 | `FLAT` → `HNSW`/`IVF`，配套 `ef`/`nprobe` 与召回率校验 | P2-1 |
| 3.2 | 把 `eval/` 接成改动门槛：PR 只跑 `probe_store.py` + `negative_probe.py`（零/低成本），全量 RAGas 按批次跑 | P1-3 |
| 3.3 | 双检索栈收敛：明确 `recipe_rag` 为唯一生产路径，`analysis/rag/retriever.py` 标注 deprecated 或删除 | P1-4 |
| 3.4 | 引入异源判官（如百炼 qwen）抽 8-10 条复核，量化自偏好偏差 | 让绝对分数可用于对外表述 |
| 3.5 | 统一集合命名：`.env` 增加 `RAG_NUTRITION_COLLECTION`，清理 `RAG_MEAL_COLLECTION`/`RAG_HEALTH_COLLECTION` 的歧义 | P2-2 |

### 优先级判断

如果只能做一件事：**做 1.1 + 1.2**。前者把"永远返回 5 条"变成"能说没有"，后者修掉向量文本的结构性错配。
两者都是小改动、可回滚、能立刻用同一基线量到效果。1.3（重排）收益明确但引入外部依赖与延迟，
放在 1.2 之后做才有干净的对照。

---

## 七、复现

```powershell
cd AgentFridge/apps/RAG
uv venv .venv-eval --python .venv/Scripts/python.exe
uv pip install --python .venv-eval/Scripts/python.exe -r eval/requirements-eval.txt

.venv-eval/Scripts/python.exe eval/probe_store.py      # 语料体检（零 LLM 成本）
.venv-eval/Scripts/python.exe eval/negative_probe.py   # 库外拒答能力
.venv-eval/Scripts/python.exe eval/score_ragas.py      # 24 条全量 RAGas
```

`golden_questions.json` 已入库，作为基线固定；`data/eval/` 存放每次运行产物（已 gitignore）。
`build_golden.py` 仅用于首次造集，**不要**在每次评估前重跑，否则历次分数不可比。

---

## 八、本次变更

| 路径 | 性质 |
| --- | --- |
| `apps/RAG/eval/`（`common.py`、`probe_store.py`、`negative_probe.py`、`build_golden.py`、`score_ragas.py`、`requirements-eval.txt`、`golden_questions.json`、`README.md`） | 新增，评估harness + 基线集 |
| `apps/RAG/.gitignore` | 新增一行 `.venv-eval/` |
| 本文件 `docs/审查/RAG检索质量评估与改进方案.md` | 新增 |

未修改任何生产代码、`pyproject.toml` 或 `uv.lock`：评估依赖通过独立 venv 与
`eval/requirements-eval.txt` 隔离，避免把 `ragas`/`langchain-core`/`pandas` 带进服务依赖。
以上均为未跟踪文件，按 [CONTRIBUTING](../../CONTRIBUTING.md) 需单独开分支提交 PR。
