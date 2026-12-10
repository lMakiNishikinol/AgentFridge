# 食品分析子智能体的文档 RAG

2026-11-08：已在 B 的食品分析子图内接入文档导入、向量检索和有来源的回答。没有新增主智能体，不参与其他子智能体的调度。①的识图流程与 R01 契约不受影响。

架构为校验增强的 2-step RAG：固定先检索再回答，带条件过滤与原文校验。尚未实现证据不足后的自适应查询改写/重检索循环；“向量＋关键词”混合检索也未启用。最新检查见 [提交前检查](提交前检查_20261108.md)。

## 1. 当前实际采用的方案

| 部分 | 首版实现 |
| --- | --- |
| Embedding | 百炼 qwen3.7-text-embedding-flash，1024 维稠密向量 |
| 文档 / 查询编码 | document / query 分开；查询指令保存在索引元数据中 |
| 索引 | 工作区内 JSON 文件，标准库余弦相似度；适合当前小规模资料 |
| 过滤 | 中文标准食品名、明确别名、生熟、保存方式、开封、温度、可选 SKU |
| 回答模型 | DeepSeek `deepseek-flash`（OpenAI 兼容 `/chat/completions`），经 LangChain 提示词链调用；由 `RAG_ANSWER_PROVIDER` 显式切换 |
| 引用验证 | 模型只能选择召回片段中的完整原文段落；不匹配则整体报错 |
| Reranker | 未启用 |
| 营养及具体日期 | 继续由原结构化资料与规则计算，文档回答不改写这些字段 |

这是已经真实调用过的首版，不是仅使用模拟向量的代码示例；自动化测试仍使用显式 fixture，不调用收费接口。

### 回答模型切换（DeepSeek / 百炼）

嵌入与回答是两条独立链路：向量化仍由百炼负责（`BailianEmbeddings` 与现有索引文件不变，
不重建索引），只有“问答生成”默认换成 DeepSeek。配置项：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `RAG_ANSWER_PROVIDER` | `deepseek` | 只接受 `deepseek` 或 `bailian`；`bailian` 为显式回退 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` | 拼成 `POST {base}/chat/completions` |
| `DEEPSEEK_MODEL` | `deepseek-flash` | 请求使用的模型名 |
| `DEEPSEEK_API_KEY` | 无 | 必填；缺失时构造阶段即失败（`RAG_ANSWER_KEY_MISSING`），不会悄悄回退百炼 |
| `DEEPSEEK_TIMEOUT` | `120` | 秒，必须大于 0 |

DeepSeek 会把请求别名映射成别的 `model` 值（实测 `deepseek-chat` 返回 `deepseek-flash`），
因此回答端只校验 `model` 是非空字符串，不做“返回模型 == 请求模型”的严格相等校验。
错误码：401/402/403 → `AUTH_FAILED`/`QUOTA_EXCEEDED`/`ACCESS_DENIED`，404 →
`MODEL_NOT_AVAILABLE`，429 → `RATE_LIMITED`，5xx → `MODEL_UPSTREAM_ERROR`，超时单独为
`MODEL_TIMEOUT`；失败不回传提供方正文。

## 2. 文件和处理顺序

```text
src/fridge_agents/analysis/rag/
├─ schemas.py          文档条件、来源、索引、检索和回答模型
├─ vectors.py          向量有效性和余弦相似度
├─ transport.py        Python 与本地 Node 适配进程通信
├─ js/
│  └─ bailian_bridge.mjs  使用官方 CLI 核心模块解析既有认证并请求接口
├─ embeddings.py       LangChain Embeddings，按最多 20 条分批
├─ ingest.py           导入、分块、建库和原子写入索引
├─ retriever.py        先按条件过滤，再进行语义检索
├─ prompts.py          摘录式回答提示词
└─ chain.py            LangChain 检索与回答服务，校验引用
```

索引导入在资料更新时执行；每次提问不重新向量化全部文档。

```text
建库：审核章节 → 段落切块 → document 向量 → 保存索引

查询：食品和已知条件 → 排除冲突/缺条件 → query 向量
     → 余弦召回 → 模型选择证据 → 原文及来源校验 → 回答

食品分析子图：校验 → 资料工具 → 营养计算 → 保存规则 → 可选 RAG
```

## 3. 已有首批资料

data/knowledge/official_guidance.json 包含 6 个核对过来源的中文摘要章节，来自：

- [FoodSafety.gov 冷藏与冷冻保存表](https://www.foodsafety.gov/food-safety-charts/cold-food-storage-charts)：生/熟禽肉与开封/未开封热狗肠。
- [FDA 食品保存说明](https://www.fda.gov/consumers/consumer-updates/are-you-storing-food-safely)：标签条件与外观判断边界。
- [FoodSafety.gov 食品安全四步骤](https://www.foodsafety.gov/keep-food-safe/4-steps-to-food-safety)：生熟分离和防漏保存。

这是自行整理的中文摘要，不是官方中文翻译，不是中国法规或某个品牌的包装说明。每章保留 URL、版本、原始章节/表格行。它们仅为小规模接入验证资料，不代表完整食品知识库。

新增资料可使用以下结构，text 也可替换为工作区内 text_path（UTF-8 文本/Markdown）。text_path 相对于 --workspace；二者不能同时填写。

```json
{
  "mode": "reference",
  "sections": [{
    "section_id": "unique_section_id",
    "title": "核对后的章节标题",
    "text": "完整保留条件和结论的正文段落……",
    "conditions": {
      "food_names": ["标准中文食品名"],
      "food_state": "cooked",
      "storage": "fridge",
      "opened": true,
      "min_temperature_c": "0",
      "max_temperature_c": "4",
      "product_sku": null
    },
    "source": {
      "source_id": "stable_source_id",
      "title": "真实来源标题",
      "url": "https://example.invalid/replace-with-verified-source",
      "version": "实际核对的来源版本与日期",
      "locator": "实际章节、表格行或页码"
    }
  }]
}
```

上面的占位结构不能直接当作真实资料。food_names=[] 只用于确实适用于所有食品的通用指南；其他条件 null 表示该资料不以此字段限制适用性，而不是调用方已经知道该条件。特定 SKU 资料不能省略 SKU 限制。

首版不自动解析 PDF、网页表格和图片：先人工提取、核对完整条件，再导入章节。按空行分段并组合为约 800 字符以内的块，来源与条件每块完整复制。字符数不是 Token 数。过长段落/表格会拒绝导入，要求先拆成有完整表头与限定条件的章节，不会静默截断。

## 4. 建立或更新索引

现有 Conda 环境已经具备本次所需依赖；没有新增 Torch、FAISS、Chroma 或 DashScope Python SDK。当前通过已安装 CLI 的官方核心模块复用认证，在隔离 Node 进程调用官方 HTTP API。没有索要或复制 API Key。

首次建库：

```powershell
F:\smart_yolo\.local\conda-envs\b-agents\python.exe -B -m fridge_agents.cli --workspace F:\smart_yolo rag-index --output .local\subagents\rag\official-guidance-v1.json
```

本机这份索引已建好，可以直接执行下一节查询。重复建库会拒绝覆盖；资料变动后确认重建时加 --overwrite，或使用新的输出文件名。自有章节目录通过 --corpus 指定。索引建库和查询会产生接口费用，不假设账号仍有免费额度。

模型、维度、地域/业务空间、query 指令或编码约定变化时必须重建索引。资料本身变化也需重建；程序会验证索引内部正文/条件/来源摘要，不能靠编辑索引正文修订旧向量。

当前适配器针对已安装 CLI 2.7.2 的 Windows 布局，仅允许当前北京官方业务空间或官方北京域名，不会换地域、改配置或自动回退其他模型。云端部署时需替换连接适配器，不能直接携带个人 CLI 目录上线。

## 5. 独立查询

```powershell
F:\smart_yolo\.local\conda-envs\b-agents\python.exe -B -m fridge_agents.cli --workspace F:\smart_yolo rag-query --input AgentFridge\apps\agents\examples\analysis_rag_request.json --rag-index .local\subagents\rag\official-guidance-v1.json --output .local\subagents\results\rag-query-live.json
```

输入与 analysis 相同，新增可选 question 和 product_sku。示例是“已知熟鸡胸肉、冷藏、4℃”的文本查询，不是在识别另一张图片，也不表示①已自动判断生熟。

输出包括 status、answer、citations、来源章节、模型名、请求 ID 和调用用量。answer 中 [1]、[2] 对应 citations 的顺序；界面可用 source.url 展示点击来源。回答是模型选取的完整中文摘要原段落，不是自由改写。

## 6. 接入食品分析子图

```powershell
F:\smart_yolo\.local\conda-envs\b-agents\python.exe -B -m fridge_agents.cli --workspace F:\smart_yolo analysis --input AgentFridge\apps\agents\examples\analysis_rag_request.json --rag-index .local\subagents\rag\official-guidance-v1.json --output .local\subagents\results\analysis-rag-live.json
```

不加 --rag-index 时维持原来的确定性分析，不调用向量或回答模型。启用后 result.rag 保存文档结果，trace 增加 retrieve_and_cite_guidance，rag_usage 保留调用用量。

该示例可能整体 status=needs_input，同时 rag.status=answered：默认营养库只有生茄子，没有熟鸡胸肉参考，也没有可计算的真实保存规则。文档可提供引用说明，但不会抹去 nutrition_reference / storage_reference 等缺失项；总热量和具体日期仍保持 null。

Python 接入时创建 BailianConnection、BailianEmbeddings、FoodRetriever 和 FoodRagService，再传入 build_analysis_agent(tools, rag_service)。这些类都在上述 rag 模块内；仍由其他同学负责什么时候调用你的子智能体。

## 7. 条件不明与失败

- 某资料要求生熟/开封/温度等条件，输入缺失时返回 needs_input 和对应字段；首版会先补齐条件，不用通用指南代替特定条件。这个分支不调用向量和回答接口。
- 食品或条件不匹配的资料不会进入证据；没有候选或分数低于阈值时返回 no_evidence，不要求模型编答案。
- 余弦阈值默认 0.3，是尚未正式校准的初始值，可在 FoodRetriever 参数中调整。它不是食品适用性的保证，条件过滤始终先执行。
- 非法 JSON、模型失败、向量数量/维度错误、伪造引用分别返回错误。拒绝引用后不输出部分答案。
- fixture 文档/索引需要显式允许，且不能与真实营养目录混用；不会把离线假向量作为云端调用成功结果。
- 临时文件、索引和调用结果限定在工作区，自动远程追踪关闭。适配器不输出认证或第三方错误原文。

## 8. 官方技术依据与验证范围

- [百炼同步文本向量接口](https://help.aliyun.com/zh/model-studio/text-embedding-synchronous-api)：Flash 批量上限、document/query、dimension 与用量字段。
- [LangChain Embeddings 接口](https://docs.langchain.com/oss/python/integrations/embeddings)：embed_documents 与 embed_query。

已完成小规模真实建库、独立查询和子图验证，详见 [RAG 验证记录](RAG验证记录_20261108.md)，测试覆盖见 tests/test_rag.py。没有进行 30～50 条人工标注检索评测，没有比较不同厂商，也没有验证模型在食品领域的最优性。上线前仍需扩大可信资料、核对条件标注、评测召回和引用表现。
