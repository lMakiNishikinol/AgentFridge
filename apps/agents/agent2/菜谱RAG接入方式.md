# agent2 菜谱 RAG 接入方式

本文是 agent2 的接入说明。菜谱采集、DeepSeek 整理、百炼向量化、Milvus 和检索服务统一由 A 维护，实际实现位于 [RAG 目录](../../../RAG/README.md)。

## 现有服务与数据

| 项目 | 配置 |
| --- | --- |
| 检索服务 | `http://127.0.0.1:8092` |
| 查询接口 | `POST /v1/recipes/search` |
| 鉴权 | `Authorization: Bearer <RAG_API_TOKEN>` |
| 向量库 | 本机 Docker Milvus Standalone |
| Milvus 数据库 / 集合 | `agentfridge_rag` / `af_recipes_v2`（检索卡向量；`af_recipes_v1` 为回滚点） |
| 文档及查询向量 | 阿里云百炼 `text-embedding-v4`，1024 维 |
| 重排 | 百炼 `gte-rerank-v2`，向量召回 20 条后重排，相关度闸门默认 0.20 |
| 菜谱整理模型 | DeepSeek `deepseek-flash` |

当前分类菜谱共 602 道，包含九类中餐 532 种及国际家常菜 70 道；另有 3 条未分类的初始真实样本。统计与筛选依据见 [批量采集验收](../../../RAG/docs/批量菜谱采集验收.md)。

## 本地启动

在已配置好环境和密钥的本机执行：

```powershell
cd E:\workingland\huawei_ICT\AgentFridge\RAG
docker compose up -d --wait
uv run --locked --env-file .env python -m recipe_rag serve
```

服务端配置保存在 `RAG/.env`，由 A 管理。agent2 调用方配置服务地址和检索 token；模型密钥由检索服务持有。`RAG_API_TOKEN` 从本机配置安全注入运行环境，文档和源码中不填写真实值。

接口说明可访问 `http://127.0.0.1:8092/docs`。`GET /health/live` 检查进程，携带 token 的 `GET /health/ready` 检查数据库就绪情况。

## 查询请求

```http
POST /v1/recipes/search
Content-Type: application/json
Authorization: Bearer <RAG_API_TOKEN>
```

```json
{
  "query": "普通家庭能做的照烧鸡腿饭",
  "top_k": 3,
  "cuisine": "日式",
  "preference": [],
  "preference_match": "any",
  "min_score": 0.2
}
```

- `query`：必填，1–2000 字符。
- `top_k`：1–50，默认 5。
- `cuisine`：可省略或为 `null`；提供时精确匹配。分类值为 `川菜`、`鲁菜`、`粤菜`、`苏菜`、`浙菜`、`闽菜`、`湘菜`、`徽菜`、`东北菜`、`西餐`、`日式`、`东南亚`、`印度菜`。
- `preference`：口味标签列表，默认 `[]`。可用值为 `sweet`、`sour`、`salty`、`bitter`、`umami`、`spicy`、`numbing`、`garlicky`、`smoky`、`mild`。
- `preference_match`：`any` 表示满足任一指定标签，`all` 表示满足全部指定标签。
- `min_score`：余弦相似度阈值，范围 -1 至 1，默认 -1。分数用于相关性排序。

查询文本由服务端向量化，并在 Milvus 中执行菜系、口味过滤及相似度检索。

## 响应与结构化字段

成功响应包含 `data` 和 `request_id`：

| 路径 | 内容 |
| --- | --- |
| `data.items[]` | 检索命中列表，未命中时为 `[]` |
| `data.items[].recipe_id` | 来源 URL 对应的稳定 SHA-256 ID |
| `data.items[].recipe` | 五字段菜谱对象 |
| `data.items[].source` | 来源站点、URL、抓取时间及来源内容哈希 |
| `data.items[].score` | 余弦相似度 |
| `data.embedding_model` | 查询使用的向量模型 |
| `data.embedding_profile` | 模型、维度与编码口径的配置标识 |
| `request_id` | 本次请求标识，排障时保留 |

`recipe` 始终只有以下五个键：

```text
cuisine: string | null
name: string
materials: [{name: string, amount: string | null}]
step: string[]
preference: 固定英文口味标签[]
```

`amount` 保留原文用量与单位，例如 `200克`、`适量`；未知为 `null`。`step` 按原文步骤顺序保存。完整 Pydantic 定义见 [models.py](../../../RAG/recipe_rag/models.py)，实际样例见 [recipe.json](../../../RAG/examples/recipe.json)。

## agent2 工具节点调用示例

以下示例只使用 Python 标准库，可放入 agent2 的高代码工具节点；调用前由 A 注入 `RAG_API_TOKEN`，服务地址可通过 `RECIPE_RAG_BASE_URL` 配置。

```python
import json
import os
from urllib.request import Request, urlopen

base_url = os.getenv("RECIPE_RAG_BASE_URL", "http://127.0.0.1:8092")
payload = {
    "query": "普通家庭能做的照烧鸡腿饭",
    "cuisine": "日式",
    "top_k": 3,
}
request = Request(
    base_url.rstrip("/") + "/v1/recipes/search",
    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + os.environ["RAG_API_TOKEN"],
    },
    method="POST",
)
with urlopen(request, timeout=90) as response:
    result = json.load(response)

for hit in result["data"]["items"]:
    recipe = hit["recipe"]
    print(recipe["name"], hit["score"], hit["source"]["url"])
```

服务端项目另有 [类型化客户端](../../../RAG/recipe_rag/agent2.py)，可在 RAG Python 环境中调用。agent2 保留菜谱的来源与 ID，供后续引用和复核。现有②食品保存规则检索沿用 [B 的 RAG 接入说明](../docs/RAG接入与使用.md)，两套资料分别使用自己的模型与索引配置。

## 异常与云端接入

失败响应为 `{"error":{"code":"错误码","message":"说明"},"request_id":"请求标识"}`。401 表示 token 无效，422 表示参数不符合接口规范；模型、Milvus 或网络故障按服务返回的状态码处理，保留错误码与请求标识。成功但命中列表为空时，按“无匹配菜谱”处理。

AgentArts 中的 `127.0.0.1` 指向云端运行容器。本地联调使用上面的地址；部署后由 A 通过既有 MCP / relay / 本地 connector 或可达的鉴权 HTTPS 检索入口接线，并配置实际服务地址。迁移 Milvus 时由 A 更新服务端连接，agent2 继续使用相同检索协议。

以上接口与字段为暂时设定，开发中可随时提出更合理的调整。涉及数据库或接口变更请告知 A，由 A 更新实现、文档和调用方。
