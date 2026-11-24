# RAG 检索质量评估（RAGas）

对 `af_recipes_v2` 集合做一次**可复现、低成本**的质量测量，并作为后续改动的回归基线。
抽样 24 条（按菜系分层，12 条报菜名 / 12 条只给约束），不是全库遍历。

> 基线分数是在 `af_recipes_v1`（整份 JSON 作向量文本）上测的，用于证明改造前的状态；
> 改造后的回归看 `bakeoff.py` 的 `card` 行与 `verify_live.py`。

## 设计

评估的是**当前运行链路**，不是静态夹具：把 golden 问题用同一份百炼 embedding profile
向量化 → 走 `RecipeStore.search`（与 `/v1/recipes/search` 完全同一条代码路径）→ 按
agent adapter 的方式渲染 top-5 上下文 → 用同一个 DeepSeek 模型生成答案 → 再交给 RAGas
打分。所以指标变化能归因到检索或生成。

| 指标 | 回答什么 | 依赖 |
| --- | --- | --- |
| faithfulness | 答案有没有超出检索内容 | judge |
| answer_relevancy | 答案是否答到问题上 | judge + embedding |
| context_precision | 有用的上下文排在前面吗 | judge + reference |
| context_recall | 参考答案的要点被检索到了吗 | judge + reference |
| answer_correctness | 答案与参考答案一致吗 | judge + embedding |
| semantic_similarity | 语义接近度（便宜、稳定的兜底） | embedding |

另外两个**不花 LLM 成本**的硬指标：`hit@k`（源菜谱是否在 top-5）、`MRR`。

## 运行

评估依赖与生产依赖分开，避免把 langchain/datasets/pandas 塞进服务的锁定依赖：

```powershell
cd AgentFridge/apps/RAG
uv venv .venv-eval --python .venv/Scripts/python.exe
uv pip install --python .venv-eval/Scripts/python.exe -r eval/requirements-eval.txt

.venv-eval/Scripts/python.exe eval/probe_store.py      # 语料体检，无 LLM 成本
.venv-eval/Scripts/python.exe eval/negative_probe.py   # 库外问题会不会被拒答
.venv-eval/Scripts/python.exe eval/score_ragas.py      # 24 条全量打分

# 嵌入文本 / 重排的对照实验（P0-3、P0-2 的决策依据）
.venv-eval/Scripts/python.exe eval/bakeoff.py questions
.venv-eval/Scripts/python.exe eval/bakeoff.py embed
.venv-eval/Scripts/python.exe eval/bakeoff.py eval
.venv-eval/Scripts/python.exe eval/gate_probe.py
```

`score_ragas.py --limit 3` 用于快速验证接线。产物写到 `data/eval/`（已被 gitignore）。

## 嵌入文本对照实验

`bakeoff.py` 只改"喂给 embedding 的文本"这一个变量，在同一批 605 条语料、同一批 24 条 golden 问题上
对全部候选精确排序（生产用 `FLAT`，故与线上等价）。当前结论：

| 变体 | hit@1 | MRR |
| --- | --- | --- |
| `json`（整份菜谱 JSON，现状） | 21/24 | 0.9306 |
| **`card`（可读句，步骤不入向量）** | **24/24** | **1.0000** |
| `card_step`（可读句＋前两步） | 23/24 | 0.9601 |
| `material_only`（只有菜名/菜系/口味/主料） | 23/24 | 0.9792 |
| `qa`（3 个生成问句，多向量取最大） | 20/24 | 0.8958 |
| `hybrid card+qa` | 21/24 | 0.9236 |

结论与取舍见 [审查报告](../../../docs/审查/RAG_P0-2_P0-3_方案与实验.md)。改 `embedding_text()`
会让 `embedding_profile` 变化，必须新建集合，旧集合留作回滚。

`gate_probe.py` 另外回答一个问题：重排分数能否把库外问题分开。实测库外 8 条的
`gte-rerank-v2` 最高分 ≤0.172，可回答 23/24 ≥0.19，而余弦区间（0.41–0.70）完全重叠——
所以相关度闸门必须架在重排分数上。

## 基准线（2026-11-23，605 条菜谱）

| 指标 | 全部 | 报菜名 | 只给约束 |
| --- | --- | --- | --- |
| faithfulness | 0.899 | 0.950 | 0.849 |
| answer_relevancy | 0.819 | 0.882 | 0.757 |
| context_precision | 0.938 | 0.958 | 0.917 |
| context_recall | 1.000 | 1.000 | 1.000 |
| answer_correctness | 0.788 | 0.858 | 0.718 |
| semantic_similarity | 0.877 | 0.892 | 0.863 |
| hit@5 / MRR | 24/24 · 0.951 | 12/12 · 0.958 | 12/12 · 0.944 |

`context_recall` 恒为 1.0 是设计使然：golden 问题的源菜谱几乎总在 top-5 内，所以瓶颈不在召回，
在**排序、相关度闸门和生成时的上下文纪律**。详见
[审查报告](../../../docs/审查/RAG检索质量评估与改进方案.md)。

## 已知局限（不要过度解读）

- **hit@5 是上界**：问题与参考都由源菜谱生成，与仓库文本共享词汇。线上用户不会这样问。
- **样本量 24**：faithfulness 的 95% CI 约 ±0.06。小于 0.05 的差异不要当结论。
- **判官同源**：生成和打分都是 `deepseek-flash`，存在自偏好偏差；跨模型复核才能定性。
- 每跑一次全量约 24×(1 次生成 + 6 项指标) 次模型调用，按 DeepSeek/Bailian 计价成本很低，
  但**不要**把它挂到每次提交的 CI 上；按改动批次跑，或只跑 `probe_store` + `negative_probe`。

## 维护

`golden_questions.json` 入库并**人工打磨**，不要每次重新生成——重新生成会让历次分数不可比。
新增菜系或更换 embedding profile 时，`probe_store.py` 的 `embedding_profile` 变化意味着
检索结果不可比，需要重建基线。
