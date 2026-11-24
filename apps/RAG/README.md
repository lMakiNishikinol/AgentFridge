# 本地 Milvus 菜谱 RAG

本目录由 **A** 建设和维护。当前使用本机 Docker **Milvus Standalone 3.0.4**，配套 etcd、MinIO 和持久卷；DeepSeek 整理菜谱，阿里云百炼生成向量，FastAPI 向高代码智能体提供检索。A 购买云端服务后自行迁移。

Agent2 营养候选检索使用同一服务的 `POST /v1/nutrition/search` 与独立集合 `af_nutrition_v1`。运行 `nutrition-index` 导入参考目录并建立向量索引。[营养目录、导入命令和 Agent2 接入方式](../agents/agent2/营养参考库字段提案.md)

批量建设已扩展至八大菜系加东北菜，并补充普通家庭可制作的西餐、日式、东南亚、印度菜。最终条数、菜系列表和来源见 [批量采集验收](docs/批量菜谱采集验收.md)，机器可读验收结果位于 `data/batch/acceptance-report.json`。

菜谱公开输出严格采用 `cuisine`、`name`、`materials`、`step`、`preference` 五个键。该采集库供②/④调用；②保存规则、③膳食指南仍须使用各自有来源与适用范围的资料。业务事实和正式画像由现有业务数据库负责。[智能体功能需求](../../docs/方案/智能体功能需求.md#rag-knowledge)

## 初次链路验证（2026-11-09）

- 用户重启后 Docker 引擎已恢复，无需登录即可拉取本次公开镜像。Milvus、etcd、MinIO 均健康，Milvus 已开启认证。
- 从 HowToCook 采集 3 条真实菜谱，DeepSeek `deepseek-flash` 整理成功，百炼 `text-embedding-v4` 返回 1024 维向量，并写入 `agentfridge_rag.af_recipes_v1`。
- 真实查询及口味过滤成功；再次入库跳过已有记录，数量保持 3。
- 检索 API 的存活、就绪、授权查询返回 200，未授权查询返回 401。
- 本地 Milvus Lite 测试和 Docker Standalone 测试覆盖持久化、过滤、配置冲突、快照导入导出；完整检查命令见下文。
- 美食天下与豆果本次返回 403，下厨房发生访问跳转；已记录并跳过。三站适配器有结构测试，尚未通过本环境的真实采集验收。

上面 3 条为初次链路样本，后续批量数据另按下述流程采集、归一和验收。真实数据、向量缓存和模型密钥保存在被 Git 忽略的本机文件中。

## 从仓库根目录 RAG 迁移

源码现位于 `apps/RAG`。本机 `.env`、`data/` 和 Python 虚拟环境不由 Git 迁移，
现有服务也不会因代码迁移自动切换。请在安排好的维护窗口完成以下步骤，迁移前
保留可恢复备份；不要在服务读写文件时复制正在变化的数据。

1. 安全复制原 `RAG/.env` 至 `apps/RAG/.env`，保持密钥不变；勿提交或打印密钥。
2. 复制原 `RAG/data/` 至 `apps/RAG/data/`，核对文件后把旧副本**移出仓库根**（或改名为
   `RAG/data.bak` 之外的位置）再删除。若配置了 `RAG_DATA_DIR` 或文件型 `RAG_MILVUS_URI`，
   先核实相对或绝对路径及实际数据位置。启动脚本与默认配置在「旧 `RAG/data` 尚在而
   新 `apps/RAG/data` 缺失」时会中止以免误用空目录，因此原位保留旧目录会持续阻断启动。
3. 在新目录重建 `.venv`，不要复制旧虚拟环境：运行 `uv sync --locked --python 3.12`。
   更新终端工作目录、定时任务、IDE 和启动脚本的路径。
4. Standalone Compose 的项目名仍为 `agentfridge-rag`；确认实际卷名与现有数据后
   才在维护窗口调整运行服务。不要执行 `docker compose down -v` 或重建数据卷。
   新路径的 `milvus.yaml` 是新的绑定挂载路径，重建容器前需确认配置一致。
   云端构建改用 `apps/RAG/Dockerfile`；原有 `rag.env` 与 `/data` 卷保持独立，
   不应复制到镜像中。部署和服务切换须另行验收。

## 十个固定口味标签

`preference` 为可多选、去重的英文字符串列表，无法判断时为 `[]`。标签描述口味，不承担营养或健康判断。

| 标签 | 含义 |
| --- | --- |
| `sweet` | 甜 |
| `sour` | 酸 |
| `salty` | 咸 |
| `bitter` | 苦 |
| `umami` | 鲜 |
| `spicy` | 辣 |
| `numbing` | 麻 |
| `garlicky` | 蒜香 |
| `smoky` | 烟熏 |
| `mild` | 清淡 |

## Pydantic 规范 v1（暂定）

唯一实现为 [models.py](recipe_rag/models.py)，导出的 JSON Schema 见 [recipe.schema.json](schemas/recipe.schema.json)。下列为核心形状；完整实现还校验标签去重并拒绝额外字段。

```python
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field
from recipe_rag.models import Taste

Name = Annotated[str, Field(min_length=1, max_length=255)]

class Material(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Name
    amount: Annotated[str, Field(min_length=1, max_length=160)] | None

class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    cuisine: Name | None
    name: Name
    materials: list[Material] = Field(min_length=1, max_length=100)
    step: list[Annotated[str, Field(min_length=1, max_length=2000)]] = Field(min_length=1, max_length=80)
    preference: list[Taste] = Field(max_length=10)
```

- `cuisine`：原文明示的菜系或地域；未提供为 `null`，不凭菜名推测。
- `name`：原文菜名。
- `materials`：食材对象列表。`amount` 保留原文用量、单位、范围和“适量”，未知为 `null`，不强制换算成克。原文合并且无法可靠拆开的食材组保留原文。
- `step`：有序字符串列表，保留原文操作、份量、温度、时间和备注。DeepSeek 不得改写已抽取的事实字段和步骤。
- `preference`：DeepSeek 根据原文描述和明确食材选择上述标签。程序校验枚举和唯一性；标签质量仍需 A 结合样本评测。

格式示例（非实际采集记录）：

```json
{
  "cuisine": null,
  "name": "蒜香蒸土豆",
  "materials": [
    {"name": "土豆", "amount": "200 克"},
    {"name": "蒜", "amount": "2 瓣"}
  ],
  "step": ["按原配方准备土豆和蒜。", "按原配方蒸熟。"],
  "preference": ["garlicky", "mild"]
}
```

[examples/recipe.json](examples/recipe.json) 是本次采集的完整五字段样例。内部 `RawRecipe`、`RecipeDocument` 另存来源、抓取时间、来源内容哈希、整理模型、整理时间和整理结果哈希，不把这些管理字段混入五字段输出。`recipe_id` 为规范化来源 URL 的 SHA-256；不同来源的同名菜谱分别保留。来源内容哈希覆盖抽取结果及口味提示，结果哈希覆盖五字段菜谱。

## 流程与来源

```mermaid
flowchart LR
  S[公开菜谱页面 / Markdown] --> R[来源适配器与 Pydantic 校验]
  R --> D[DeepSeek 整理与口味标签]
  D --> J[五字段 JSONL 与来源记录]
  J --> E[百炼文档向量化]
  E --> M[本机 Milvus]
  A[agent2 高代码工具] --> API[鉴权检索 API]
  API --> Q[百炼查询向量化]
  Q --> M
  M --> API
```

| `--sites` | 来源入口 | 当前适配 |
| --- | --- | --- |
| `howtocook` | [HowToCook](https://github.com/Anduin2017/HowToCook) | README 发现菜谱，解析原料、计算、操作章节；采用 [Unlicense](https://github.com/Anduin2017/HowToCook/blob/master/LICENSE)。本次真实采集来源。 |
| `meishichina` | [美食天下](https://home.meishichina.com/recipe.html) | 原料和步骤 CSS，Recipe JSON-LD 后备解析。 |
| `douguo` | [豆果](https://www.douguo.com/jingxuan) | 食材和步骤 CSS，Recipe JSON-LD 后备解析。 |
| `xiachufang` | [下厨房](https://www.xiachufang.com/category/40076/) | 食材和步骤 CSS，Recipe JSON-LD 后备解析。 |
| `aichaxun` | [爱查询菜谱](https://caipu.aichaxun.com/) | 九类菜系目录；解析完整正文的食材和步骤，排除摘要及食疗宣传。 |
| `zuocaicai` | [做菜菜网](https://www.zuocaicai.com/caipu/) | 分页发现；食材表与菜系标签；按 `data-id` 恢复原文被打乱的步骤顺序。 |

爬虫声明自己的 User-Agent，检查 robots，按站点至少间隔 2 秒并遵守更长的 Crawl-delay，限制页面大小及尝试次数。收到 403/418/429 停止该站采集；无法核实 robots 时停止。robots 明确 404 按不存在规则处理。跳转不会自动追随，需要核对规范 URL。解析结果缺少食材或步骤时拒收。不会登录、解验证码或伪装浏览器绕过限制。

自动发现读取各站一个目录页；使用 `--urls-file` 可输入更多已核对的公开 HTTPS 菜谱 URL。该文件按行填写，只接受所选站点的菜谱路径；禁止站点会被记录而不会尝试绕过。

## 安装与启动

要求 Windows Docker Desktop（Linux 容器）、Python 3.12、uv。在 `AgentFridge/apps/RAG` 执行：

```powershell
python init_env.py
uv sync --locked --python 3.12 --extra dev
docker compose config --quiet
docker compose up -d --wait --wait-timeout 240
uv run --locked --env-file .env python -m recipe_rag init
```

`init_env.py` 生成随机 Milvus、MinIO 密码和检索 API token，并保留已有 `.env`。在本机 `.env` 填入 `DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`。本次提供的密钥已写入本机被忽略的 `.env` 并验证，示例和代码不含真实密钥。

| 配置 | 当前值 |
| --- | --- |
| `RAG_MILVUS_URI` | `http://127.0.0.1:19530` |
| `RAG_MILVUS_DATABASE` | `agentfridge_rag` |
| `RAG_RECIPE_COLLECTION` | `af_recipes_v2` |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` |
| `DEEPSEEK_MODEL` | `deepseek-flash` |
| `BAILIAN_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1`（本次调用成功） |
| `RAG_EMBEDDING_MODEL` | `text-embedding-v4` |
| `RAG_EMBEDDING_DIM` | `1024` |
| `RAG_EMBEDDING_REVISION` | `bailian-v4-recipe-v1`（应用自行维护的编码版本） |
| `RAG_API_TOKEN` | 本机随机生成，API 使用 Bearer 鉴权 |

百炼也可配置官方业务空间域名，须与密钥地域匹配；本次保持已验证的北京接口。模型密钥仅发往相应官方域名。模型选型依据：[DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/) · [百炼 Embedding](https://help.aliyun.com/zh/model-studio/embedding-interfaces-compatible-with-openai)。

启动检索 API：

```powershell
uv run --locked --env-file .env python -m recipe_rag serve
```

API 默认监听 `127.0.0.1:8092`。以后可用 `.\start_rag.ps1` 一次启动依赖与检索 API；已占用端口时不要重复启动。Ctrl+C 停 API；`docker compose stop` 停数据库，`docker compose up -d --wait` 恢复。Docker 命名卷保存数据；`docker compose down -v` 会删除卷，不用于日常停止。改动 Milvus 映射端口时同步修改 URI。已有账号密码须通过账号管理修改，仅编辑 `.env` 不会更改已有卷中的密码。

## 采集、整理、向量化和检索

先以小批量运行完整流程：

```powershell
uv run --locked --env-file .env python -m recipe_rag run --sites howtocook --limit-per-site 3
```

各步骤也可分别执行：

```powershell
uv run --locked --env-file .env python -m recipe_rag crawl --sites meishichina douguo xiachufang howtocook --limit-per-site 3
uv run --locked --env-file .env python -m recipe_rag summarize
uv run --locked --env-file .env python -m recipe_rag index
uv run --locked --env-file .env python -m recipe_rag search '甜味土豆' --preference sweet --top-k 3
uv run --locked --env-file .env python -m recipe_rag stats
```

`crawl --urls-file urls.txt --sites howtocook --limit-per-site 10` 按指定清单抓取；`--refresh` 重新获取已有 URL。`summarize --limit N`、`index --limit N` 限制本次处理量。采集失败输出站点及错误码；全部来源均无新增且无已知记录时退出码为 2，模型、配置、存储失败为 1。

| 本机文件 | 用途 |
| --- | --- |
| `data/raw.jsonl` | 抽取结果、来源及口味原文提示 |
| `data/documents.jsonl` | DeepSeek 整理结果和完整溯源记录 |
| `data/recipes.jsonl` | 每行仅含五个约定字段，供外部消费 |
| `data/vectors/<profile>/` | 文档向量缓存，按内容哈希复用 |
| `data/snapshots/` | 导出快照；包含向量，不含账号密钥 |

每条处理后原子保存结果，失败可从已完成记录继续。向量按至多 10 条分批请求；当前入库逐条处理，缓存避免重复文档请求。查询始终调用真实模型。单条编码文本超过 6000 字符会拒绝，避免静默截断；后续由 A 决定拆分规范。API 瞬时失败有限重试，鉴权失败立即报错，不采用随机向量或静默替代模型。

## 批量采集、家庭厨房筛选及去重

八大菜系与东北菜按来源目录和详情页标签分类，先采集候选，再以 DeepSeek 整理口味、归一菜名。不同来源的同名菜、宣传前缀和别名不用于重复计数。原始菜名、原料与步骤保持原文；`canonical_name` 仅存在于管理记录中。原始版本保留在本机备份。

```powershell
uv run --locked --env-file .env python -m recipe_rag regional-crawl --per-cuisine 64 --max-pages 30
uv run --locked --env-file .env python -m recipe_rag batch-process --workers 4 --batch-size 8
uv run --locked --env-file .env python -m recipe_rag curate
uv run --locked --env-file .env python -m recipe_rag curate --apply
uv run --locked --env-file .env python -m recipe_rag acceptance
```

`batch-process --follow` 可以在另一个终端跟随正在运行的中式采集进程，使用原子检查点续传；并发模型请求有上限，文档向量按批缓存。批量模式采用 `recipe-summary-v2-tags`：DeepSeek 返回逐项口味标签，程序组装为完整五字段输出，防止模型改写用量、温度、时间或步骤。

补充国际家常菜的流程在中式采集结束后执行：

```powershell
uv run --locked --env-file .env python -m recipe_rag international-crawl --max-pages 15
uv run --locked --env-file .env python -m recipe_rag international-merge
uv run --locked --env-file .env python -m recipe_rag batch-process --workers 4 --batch-size 8
uv run --locked --env-file .env python -m recipe_rag curate
uv run --locked --env-file .env python -m recipe_rag curate --apply
uv run --locked --env-file .env python -m recipe_rag acceptance
```

国际菜系归并为 `西餐`、`日式`、`东南亚`、`印度菜`：意大利/法国/西餐归西餐，日本料理归日式，泰国/越南/东南亚归东南亚。保留来源分类依据；这种实用分组不表示菜肴只有一种地域归属。

国际菜额外经过两层家庭厨房筛选：

- 先按常见菜名发现，检查原料、步骤完整性及复杂度；排除稀有食材、刺身、生鱼片、专业烤炉/馕坑/扒炉、真空低温设备、液氮、喷枪、复杂开酥等。
- DeepSeek 按完整原配方判断普通家庭是否能完成，记录逐菜理由。允许普通锅具、电饭锅、微波炉和小型家用烤箱，以及超市常见调味品、咖喱块/粉、椰浆、味噌等。不会通过改写配方、假设替换食材或省略步骤让菜谱过关。

国际候选与审批先保存在独立暂存目录，确认采集结束后再合并，避免与中式采集互相覆盖。只接纳通过厨房筛选的菜谱，随后统一去重。`curate --apply` 要求采集与整理均已结束；会备份原始 JSONL，并移除本批重复菜谱对应的 Milvus 记录，可从备份与向量缓存恢复。

最终验收要求 **九类中餐去重后独立超过 500 种**，国际补充不用于凑中餐数量。验收逐条核对源数据事实、分类依据、菜名身份、Milvus 元数据及真实向量，导出：

| 文件 | 内容 |
| --- | --- |
| `data/exports/home-recipes.jsonl` | 九类中餐与四类国际家常菜的完整五字段输出 |
| `data/exports/chinese-home-recipes.jsonl` | 单独的九类中餐 |
| `data/exports/international-home-recipes.jsonl` | 单独的国际家常菜 |
| `data/exports/by-cuisine/*.jsonl` | 按菜系分组的五字段输出 |
| `data/exports/catalog.csv` | 菜名、标准菜名、菜系、来源 URL 与分类 URL，便于人工复核 |
| `data/batch/classification.json` | 来源菜系分类证据 |
| `data/batch/dish-identities.json` | DeepSeek 菜名归一与去重依据 |
| `data/international/home-reviews.json` | 国际菜普通家庭厨房适用性判断及理由 |
| `data/batch/acceptance-report.json` | 最终入库验收及统计，以此为准 |

采集与整理过程报告可能包含后续被合并的候选，不代表最终不同菜品数。标签、菜系和家庭适用性仍可在实际使用中纠正；由 A 更新管理记录并重新验收。这一批是实际来源采集，尚未经独立烹饪实做评测。

## Milvus 落库字段

一个来源菜谱对应一行；本期使用 `FLAT + COSINE`、Strong 一致性，适合小规模验证。动态字段关闭。大规模索引参数后续由 A 评测调整。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `recipe_id` | VARCHAR(64)，主键 | 规范化来源 URL 的 SHA-256 |
| `name` | VARCHAR(1024) | 菜名，便于展示 |
| `cuisine` | VARCHAR(1024) | 菜系，未知存空字符串；公开 JSON 仍为 null |
| `recipe` | JSON | 严格的五字段菜谱 |
| `source` | JSON | `site`、`url`、`fetched_at`、`content_hash` |
| `document` | JSON | 完整 RecipeDocument，包含整理模型、版本、时间及结果哈希 |
| `content_hash` | VARCHAR(64) | 整理结果哈希 |
| `embedding_profile` | VARCHAR(64) | 编码配置哈希 |
| `embedding` | FLOAT_VECTOR(1024) | 百炼真实向量 |

单个 JSON 限制 60000 UTF-8 字节；向量检查维度、有限值和非零。集合字段、维度、索引或编码配置冲突时停止，不覆盖原集合。相同 URL 更新采用整行 upsert，避免重复及新旧字段混合。

`embedding_profile` 绑定百炼 endpoint、模型名、应用 revision、维度和检索卡文本格式。文档和查询必须一致。更换这些配置需使用新集合并重新向量化；仅更换 Milvus 的本地/云端地址不改变 profile。模型服务别名的实际版本变化仍需 A 维护 revision 并重新评测。

## 检索卡（向量文本）

向量化和重排都使用 `Recipe.search_card()` 生成的一句话，**不含步骤**：

```text
菜名：火腿番茄蛋三明治；菜系：浙菜；口味：咸/鲜/蒜香；主料：吐司、火腿、鸡蛋、番茄、沙拉酱
```

主料取前 8 项，步骤只随上下文返回、不进向量。这不是风格偏好，是实测结论：在 605 条语料
和 24 条固定问题上，把整份菜谱 JSON 换成这张卡后 `hit@1` 从 21/24 升到 24/24、`MRR` 从
0.9306 升到 1.0000；把前两步加回向量则回落到 23/24。完整对照与阈值来源见
[审查报告](../../docs/审查/RAG_P0-2_P0-3_方案与实验.md)。

该变更使 `embedding_profile` 改变，因此集合从 `af_recipes_v1` 迁到 `af_recipes_v2`，迁移用：

```powershell
uv run --locked --env-file .env python -m recipe_rag reindex --from af_recipes_v1
```

`reindex` 只重算向量、逐条按主键 upsert，文档内容原样复制；旧集合保留作回滚点，
确认新集合验收通过后再单独清理。

Docker 卷名为 `agentfridge-rag_etcd_data`、`agentfridge-rag_minio_data`、`agentfridge-rag_milvus_data`。etcd 和 MinIO 仅在 Compose 网络可见；Milvus 19530 和健康端口 9091 只映射本机。

## agent2 预留检索接口

入口：`POST http://127.0.0.1:8092/v1/recipes/search`；Header：`Authorization: Bearer <RAG_API_TOKEN>`。成功返回 `data` 与 `request_id`；失败返回 `error.code`、`error.message` 与 `request_id`。模型/数据库不可用时明确返回错误。

请求：

```json
{
  "query": "蒜香清淡的蔬菜",
  "top_k": 5,
  "cuisine": null,
  "preference": ["garlicky", "mild"],
  "preference_match": "all",
  "min_score": 0.2,
  "min_relevance": 0.2
}
```

`query` 1–2000 字符，`top_k` 1–50。`cuisine` 为精确匹配，`preference_match` 可选 `any`/`all`；过滤条件在 Milvus 检索时执行。`min_score` 为余弦相似度阈值（-1 至 1）。

`min_relevance` 是**两阶段检索的相关度闸门**，量纲是重排分数（0–1），不是余弦：不传则用服务端 `RAG_MIN_RELEVANCE`（默认 0.20），传 `0` 关闭闸门。服务端先按 `RAG_RECALL_K`（默认 20）做向量召回，再用百炼 `gte-rerank-v2` 重排；重排最高分低于闸门时返回 `items: []`，表示"库里没有合适答案"。重排不可用时降级为纯向量排序且**不施加闸门**，不会因为外部服务抖动把结果打成全空。

响应形状：

```text
{
  "data": {
    "items": [{"recipe_id": "64位哈希", "recipe": "五字段对象", "source": "来源对象", "score": 0.7}],
    "embedding_model": "text-embedding-v4",
    "embedding_profile": "64位哈希",
    "retrieval": {"recall_k": 20, "recalled": 20, "reranked": true, "threshold": 0.2,
                  "top_score": 0.44, "rejected": false, "degraded": false}
  },
  "request_id": "请求标识"
}
```

`score` 仍是余弦相似度，含义未变；但 `retrieval.reranked` 为真时**`items` 的顺序由重排决定**，调用方不要再按 `score` 重排。`retrieval.rejected` 为真表示闸门拦下了本次结果，此时 `items` 为空。

该形状示意中的字符串占位实际返回为对象。完整输入输出由 OpenAPI `/docs` 和 [api.py](recipe_rag/api.py) 定义。`GET /health/live` 无需鉴权；`GET /health/ready`、`GET /v1/recipes/preferences` 需要鉴权。

[agent2.py](recipe_rag/agent2.py) 提供已验证的类型化 HTTP 客户端，可在 RAG 项目环境中调用：

```python
import os
from recipe_rag.agent2 import RecipeRagClient

client = RecipeRagClient("http://127.0.0.1:8092", os.environ["RAG_API_TOKEN"])
try:
    result = client.search("甜味土豆", preference=["sweet"], top_k=3)
    for hit in result.items:
        print(hit.recipe.name, hit.score, hit.source.url)
finally:
    client.close()
```

此轮预留接口和客户端，尚未改动 B 的 agent2 工作流。agent2 可以在自身工具节点经 HTTP 调用，或通过项目 MCP/本地 connector 适配。②现有保存规则索引与该菜谱库分别配置；不要把不同 embedding 模型的向量混用。来源网页作为证据数据处理，最终业务写回走既有权限和确认流程。

云端 AgentArts 中的 `127.0.0.1` 不指向本机。当前本地联调使用上述地址；后续由 A 提供云地可达的鉴权 HTTPS 入口或既有 connector，再把工具指向该入口。无需创建低代码智能体。

## 迁移上云

采集和写入暂停期间导出完整快照：

```powershell
uv run --locked --env-file .env python -m recipe_rag export data/snapshots/recipes-v1.jsonl
```

快照包含编码配置、完整 RecipeDocument、向量、记录数及 SHA-256 校验尾行。选择新文件名，命令不会覆盖已有快照。把快照和需要的原始 JSONL、缓存复制至云端；密钥通过云端环境另行配置。

在云端 `.env` 修改 Milvus URI、账号密码和目标库/集合名，保持百炼编码配置一致，再执行：

```powershell
uv run --locked --env-file .env python -m recipe_rag init
uv run --locked --env-file .env python -m recipe_rag import data/snapshots/recipes-v1.jsonl
uv run --locked --env-file .env python -m recipe_rag stats
```

导入先完整校验快照、哈希、模型配置与维度，再写目标集合；按主键 upsert，可在中断后重试。记录身份冲突、截断或不同模型向量会拒绝。此格式只适用于本项目菜谱集合，不是整台 Milvus 集群备份。服务端账号当前使用 root；目标服务的凭据与连接方式由 A 按购买的服务配置。

可选 Milvus Lite 仅用于无 Docker 开发及隔离测试：将 URI 设为本机 `.db` 路径，数据保存在该目录中。当前正式本地数据实际位于 **Docker Standalone**。Lite 与 Standalone 之间使用同样的导出/导入命令迁移。[Milvus 官方 Compose](https://raw.githubusercontent.com/milvus-io/milvus/v3.0.5/deployments/docker/standalone/docker-compose.yml)

## 检查与后续范围

```powershell
uv run --locked --extra dev python -m pytest -q --basetemp data/pytest_local
$env:RAG_RUN_SERVER_TESTS='1'
uv run --locked --extra dev --env-file .env python -m pytest -q --basetemp data/pytest_server
Remove-Item Env:RAG_RUN_SERVER_TESTS
```

默认测试用临时 Milvus Lite；显式启用后追加 Docker Standalone 往返及快照检查，在独立 `agentfridge_rag_validation` 数据库建立随机测试集合，结束删除本次测试集合，不修改正式菜谱集合。

③指南及④审核发布的原始预留规范保存在 [knowledge-schema-v0.1.md](docs/knowledge-schema-v0.1.md)，旧入口 `init_milvus.py` 仅用于这些预留集合。后续接入顺序仍为④饮食建议 → ②保存规则 → ③膳食指南，资料收集、维护和数据库开发均由 A 负责。

**以上字段、标签和实现均为暂时设定。开发过程中发现更合理的方案可随时提出；涉及数据库或接口修改请立即告知 A，由 A 立刻安排数据库相关开发，并同步更新规范和调用方。**
