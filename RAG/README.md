# RAG 知识库与高代码接入

A 负责本目录的数据库配置、Pydantic 规范、知识资料和检索接入。接入顺序为④饮食建议、②保存规则、③膳食指南。本轮先确定③④的知识数据模型，供后续整理资料和编写导入器使用。[智能体功能需求](../docs/方案/智能体功能需求.md#rag-knowledge)

RAG 检索层保存可检索的参考知识。业务关系库的 `household_profiles` 保存③读取的正式画像，`recipe_history` 保存④经用户确认的方案，`intakes` 保存实际摄入。AgentArts 中的智能体按项目接口取得授权业务事实和检索结果。[跨业务契约](../docs/接口规范/跨业务通信契约_v0.2.md)

## 高代码实现方案与核验（2026-11-09）

本项目统一采用 Python、LangChain 和 LangGraph 高代码实现智能体及检索调用。AgentArts 官方 SDK 支持托管此类代码，运行时支持公网和私网出网。Python 代码可以调用模型服务和自行实现的检索 API。平台原生知识库目前对高代码运行时的直接使用仍有限制，本方案以独立的代码检索层接入知识数据。[SDK 介绍](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_037.html) · [运行时部署和出网配置](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_031.html) · [知识库使用限制](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_101.html)

### 建议的云端结构

```mermaid
flowchart LR
    A[AgentArts 高代码智能体] --> B[Python RAG 工具]
    B --> C[受鉴权的 Python 检索 API]
    C --> D[百炼查询向量化]
    C --> E[云端 PostgreSQL + pgvector 知识库]
    A --> F[DeepSeek 模型接口]
```

云端向量存储建议选用华为云 RDS for PostgreSQL 的 pgvector。官方支持向量类型、近邻检索和余弦距离，需在所选实例中核对 `vector` 插件可用性。这是替代自建 Milvus 的候选选型，实际实例、费用和部署由 A 确定。[华为云 pgvector 文档](https://support.huaweicloud.com/usermanual-rds-pg/rds_09_0062.html)

- **建库链路**。采集原文 → Pydantic 校验 → DeepSeek 整理 → 百炼文档向量化 → 写入云端知识库。原始来源、资料版本和内容摘要随记录保存。
- **查询链路**。高代码图调用 RAG 工具 → 检索 API 校验输入并生成查询向量 → 按已发布版本及适用条件过滤、向量检索 → 返回正文、结构化资料、来源、版本和分数。
- **业务边界**。云端知识库采用独立数据库和凭据，存放公共参考知识。库存、正式画像和用户确认仍通过既有业务工具及 PostgreSQL 事务处理。检索 API 负责确定性的查询与校验，AgentArts 运行时代码负责智能体编排。
- **网络配置**。建议高代码运行时调用受鉴权 HTTPS 检索服务，检索服务通过 VPC 访问知识库。运行时调用 DeepSeek、检索服务调用百炼的出口分别验证。公网/私网模式及需要的 NAT、路由按实际部署配置。

摘要模型拟用 `deepseek-flash`。用户已确认向量密钥来自阿里云百炼，菜谱库拟用 `text-embedding-v4`、1024 维，具体地域和 Base URL 在接入时核对。文档和查询采用同一模型与编码口径，更新 embedding profile 后重建索引。[DeepSeek 模型说明](https://api-docs.deepseek.com/quick_start/pricing/) · [百炼向量接口](https://help.aliyun.com/zh/model-studio/text-embedding-synchronous-api/)

### 现有代码与上线缺口

②已实现 LangGraph 子图及带适用条件、来源验证的代码式 RAG，当前使用本地 JSON 向量索引。其 `BailianConnection` 通过本机 Node 和 CLI 认证目录调用模型。上线时需提供读取运行时凭据的 HTTP/SDK 连接器，并接入云端检索客户端。当前 B 的 embedding 为 `qwen3.7-text-embedding-flash`，与上述菜谱库模型分别标识，查询选择对应的索引配置。[② RAG 使用说明](../apps/agents/docs/RAG接入与使用.md)

对外调用入口需使用 `AgentArtsRuntimeApp` 的 `@app.entrypoint` 封装高代码图，并提供健康检查。API 数据模型继续显式校验请求和响应。部署时把依赖和入口打包为匹配运行时架构的镜像，按实际输入输出验收。[SDK 应用框架](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_038.html)

本轮已验证官方能力与本地 SDK 入口，具体结果见下方。云端向量实例、真实模型调用、AgentArts 发布和公网/VPC 连通仍需实际环境验收。

| 核验项 | 结果与范围 |
| --- | --- |
| ②已有 RAG 测试 | `test_rag.py`、`test_rag_cli.py` 共 42 项通过。使用 fixture 和测试替身，临时目录显式放在 E 盘工作区。 |
| 高代码入口 | AgentArts SDK `0.1.10` 与项目锁定的 LangGraph `1.2.20` 在 Python 3.12 的隔离环境中运行成功。`GET /ping`、`POST /invocations` 均返回 200，并实际执行一个本地图节点。 |
| 云端知识存储 | 华为云官方确认支持 pgvector，待选择实际 RDS 实例并核验插件、建表和近邻查询。 |
| 模型与网络 | 待验证百炼对应地域的向量接口、DeepSeek 调用，以及运行时到检索 API 的连通性。 |

## 现有 Milvus 开发配置

| 配置 | 本轮设定 |
| --- | --- |
| Milvus | Standalone `v2.6.26`，配套 etcd 和 MinIO，独立 Compose 项目 `agentfridge-rag`。 |
| Python | 3.12，PyMilvus `2.6.18`，Pydantic `2.14.3`，依赖由 `uv.lock` 锁定。 |
| 数据库 | `agentfridge_rag`。 |
| ④集合 | `af_meal_knowledge_v1`，保存菜谱、剩菜改造做法及其替代说明。 |
| ③集合 | `af_health_guidelines_v1`，保存带适用人群和来源的膳食指南条目。 |
| 向量 | 暂定 `BAAI/bge-m3` 的 1024 维 dense 向量。模型版本固定在 `.env.example`，实际向量生成服务在后续接入。 |
| 索引 | `HNSW`，`COSINE`，`M=16`，`efConstruction=200`。后续查询可从 `ef=64`、`top_k=10` 开始评测。 |
| 持久化 | Docker 命名卷 `etcd_data`、`minio_data`、`milvus_data`。 |
| 本机访问 | `127.0.0.1:19530`，健康检查端口 `127.0.0.1:9091`。 |

Compose 依照 Milvus 的 2.6 部署配置组织服务，启用用户认证并使用本机生成的密码。BGE-M3 官方模型卡给出的 dense 维度为 1024。[Milvus 部署配置](https://raw.githubusercontent.com/milvus-io/milvus/v2.6.26/deployments/docker/standalone/docker-compose.yml) · [Milvus 认证](https://milvus.io/docs/v2.6.x/authenticate.md) · [BGE-M3 模型卡](https://huggingface.co/BAAI/bge-m3)

## 启动和建库

Windows 使用 Docker Desktop 的 Linux 容器引擎。在本目录执行以下 PowerShell 命令。

```powershell
python init_env.py
uv sync --locked --python 3.12
docker compose config --quiet
docker compose up -d --wait --wait-timeout 240
uv run --locked --env-file .env python init_milvus.py
docker compose ps
```

`init_env.py` 生成被 Git 忽略的 `.env`，已有配置会保留。`init_milvus.py` 创建数据库、两个空集合和索引，然后加载集合。重复执行会检查字段、模型配置和索引是否一致，冲突时输出错误。更换 embedding 模型、版本或维度时使用新的集合名并重新生成向量。

以下命令只检查 SDK、配置和集合定义，可在 Docker 引擎尚未就绪时执行。

```powershell
uv run --locked --env-file .env python init_milvus.py --dry-run
```

日常停止使用 `docker compose stop`，再次运行使用 `docker compose up -d --wait`。密码用于初始化新卷中的账号，已有账号的密码修改使用 Milvus 账号管理功能。改动映射端口时，同时修改 `.env` 的 `RAG_MILVUS_URI`。

### 本次验证状态（2026-11-09）

依赖安装、Compose 静态校验、SDK 集合定义检查和本文 Pydantic 示例校验已通过。初始化重试和维度冲突分支使用 SDK 形状的存储替身检查，真实 Milvus 建库与检索尚待执行。

本机 Docker Desktop 在 `dockerInference` 或 Secrets Engine 的 socket 初始化阶段出现 Windows 错误 1920，Linux 引擎启动失败。排查时把仅含运行 socket 的两个目录改名备份到 `%LOCALAPPDATA%\Docker\run.rag-backup-20261109` 和 `%LOCALAPPDATA%\docker-secrets-engine.rag-backup-20261109`。重启后同类错误仍出现。Docker 引擎恢复后，继续执行上面的 Compose 启动和建库命令。

## Milvus 字段

两个集合使用相同的物理字段，`metadata` 通过 Pydantic 区分菜谱和指南。每行对应一个可引用片段。关闭动态字段，全部字段显式提供。

| 字段 | Milvus 类型 | 约束与用途 |
| --- | --- | --- |
| `chunk_id` | VARCHAR(64)，主键 | SHA-256，按来源、版本、条目和片段序号生成。 |
| `entry_id` | VARCHAR(64) | 稳定的菜谱或指南条目 ID。 |
| `source_ref` | VARCHAR(64) | 原始资料引用，与 `metadata.source.source_ref` 一致。 |
| `source_version` | VARCHAR(64) | 必填资料版本，与 `metadata.source.version` 一致。 |
| `chunk_index` | INT64 | 条目内片段序号，从 0 开始。 |
| `content_hash` | VARCHAR(64) | `text` 的 UTF-8 SHA-256。 |
| `status` | VARCHAR(16) | `draft`、`approved`、`retired`。检索采用已审核且在当前发布清单中的版本。 |
| `embedding_profile` | VARCHAR(64) | 模型 ID、模型版本、维度和向量使用口径的配置哈希。 |
| `title` | VARCHAR(1024) | 片段标题，最大 1024 UTF-8 字节。 |
| `text` | VARCHAR(32768) | 用于生成 embedding 和交给模型的证据正文，最大 32768 UTF-8 字节。 |
| `metadata` | JSON | 下述 `RecipeMetadata` 或 `GuidelineMetadata`，本项目限制为 60000 UTF-8 字节。 |
| `embedding` | FLOAT_VECTOR(1024) | 真实模型输出，长度取 `RAG_EMBEDDING_DIM`，各分量有限且整条向量非零。 |

`VARCHAR` 的长度按 UTF-8 字节校验。JSON 使用项目规定的序列化方式计量，60000 字节上限为 Milvus 单字段 65536 字节限制留出余量。[Milvus JSON 字段](https://milvus.io/docs/v2.6.x/json-field-overview.md)

## Pydantic 规范 v0.1（暂定）

以下 Python 代码定义本轮的数据规范，供后续导入与检索实现使用。共享的 ID、数量和 `SourceRef` 直接复用 `fridge_bridge`。数量使用十进制定点字符串，已知数量配单位，未知数量与单位同为 `null`。

```python
import hashlib
import json
import os
from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, HttpUrl, model_validator
from fridge_bridge.business import Amount, Name, SourceRef, Text, Unit
from fridge_bridge.contracts import DTO, ID, Digest

EMBEDDING_DIM = int(os.environ["RAG_EMBEDDING_DIM"])
EMBEDDING_PROFILE = hashlib.sha256(json.dumps([
    os.environ["RAG_EMBEDDING_MODEL"], os.environ["RAG_EMBEDDING_REVISION"],
    EMBEDDING_DIM, "dense-cosine-v1",
], separators=(",", ":")).encode("utf-8")).hexdigest()
VectorValue = Annotated[
    float, Field(strict=True, allow_inf_nan=False, ge=-3.4028234e38, le=3.4028234e38)
]


class KnowledgeSource(SourceRef):
    kind: Literal["knowledge"] = "knowledge"
    version: ID
    publisher: Name
    public_url: HttpUrl | None = None
    published_on: date | None = None
    usage_note: Text


class RecipeIngredient(DTO):
    food_key: ID
    name: Name
    quantity: Amount | None
    unit: Unit | None

    @model_validator(mode="after")
    def quantity_and_unit(self):
        from decimal import Decimal
        if (self.quantity is None) != (self.unit is None):
            raise ValueError("quantity and unit must be supplied together")
        if self.quantity is not None and Decimal(self.quantity) <= 0:
            raise ValueError("quantity must be positive")
        return self


class KnowledgeMetadata(DTO):
    source: KnowledgeSource
    tags: list[Name] = Field(default_factory=list, max_length=30)
    reviewed_by: ID | None = None
    reviewed_at: AwareDatetime | None = None


class RecipeMetadata(KnowledgeMetadata):
    kind: Literal["recipe"] = "recipe"
    mode: Literal["reheat", "remix", "new"]
    servings: Annotated[int, Field(strict=True, ge=1, le=100)] | None
    ingredients: list[RecipeIngredient] = Field(min_length=1, max_length=100)
    steps: list[Text] = Field(min_length=1, max_length=50)
    substitution_notes: list[Text] = Field(default_factory=list, max_length=30)
    known_allergens: list[Name] = Field(default_factory=list, max_length=30)
    allergen_review_complete: bool = Field(default=False, strict=True)
    missing_fields: list[Name] = Field(default_factory=list, max_length=30)


class GuidelineMetadata(KnowledgeMetadata):
    kind: Literal["guideline"] = "guideline"
    topic: Literal["balanced_diet", "food_variety", "salt_oil", "meal_rhythm"]
    applicable_populations: list[Name] = Field(min_length=1, max_length=30)
    excluded_populations: list[Name] = Field(default_factory=list, max_length=30)
    applicability_notes: Text
    advice: Text


class KnowledgeChunk(DTO):
    chunk_id: Digest
    entry_id: ID
    source_ref: ID
    source_version: ID
    chunk_index: int = Field(strict=True, ge=0, le=9223372036854775807)
    content_hash: Digest
    status: Literal["draft", "approved", "retired"] = "draft"
    embedding_profile: Digest
    title: Name
    text: Annotated[str, Field(min_length=1, max_length=32768)]
    metadata: Annotated[RecipeMetadata | GuidelineMetadata, Field(discriminator="kind")]
    embedding: list[VectorValue] = Field(
        min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM
    )

    @model_validator(mode="after")
    def validate_record(self):
        if self.source_ref != self.metadata.source.source_ref:
            raise ValueError("source_ref does not match metadata")
        if self.source_version != self.metadata.source.version:
            raise ValueError("source_version does not match metadata")
        identity = [self.source_ref, self.source_version, self.entry_id, self.chunk_index]
        identity_bytes = json.dumps(identity, separators=(",", ":")).encode("utf-8")
        if self.chunk_id != hashlib.sha256(identity_bytes).hexdigest():
            raise ValueError("chunk_id does not match the immutable identity")
        if self.content_hash != hashlib.sha256(self.text.encode("utf-8")).hexdigest():
            raise ValueError("content_hash does not match text")
        if not self.text.strip():
            raise ValueError("text must contain evidence")
        if len(self.title.encode("utf-8")) > 1024 or len(self.text.encode("utf-8")) > 32768:
            raise ValueError("VARCHAR byte limit exceeded")
        metadata_json = json.dumps(
            self.metadata.model_dump(mode="json"), ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        )
        if len(metadata_json.encode("utf-8")) > 60000:
            raise ValueError("metadata byte limit exceeded")
        if self.embedding_profile != EMBEDDING_PROFILE:
            raise ValueError("embedding model configuration mismatch")
        if not any(self.embedding):
            raise ValueError("embedding must be nonzero")
        if self.status == "approved" and (
            self.metadata.reviewed_by is None or self.metadata.reviewed_at is None
        ):
            raise ValueError("approved knowledge requires a review record")
        return self
```

①②中的具体批次引用由业务流程提供。知识库菜谱中的 `food_key` 表达标准食材，④取得真实库存后再把所需食材匹配成 `MealOption.ingredients` 的 `lot_id`。已知过敏原和检查完整性一同保留，后端结合真实食材、替代项和用户禁忌检查可行性。

## ④菜谱知识的 metadata 示例

此例为格式演示，状态为 `draft`。正式入库时将对应正文、来源和模型输出组装成完整 `KnowledgeChunk`。

```json
{
  "kind": "recipe",
  "source": {
    "source_ref": "team_recipe_001",
    "kind": "knowledge",
    "title": "团队清蒸豆腐资料",
    "version": "v1",
    "publisher": "AgentFridge团队",
    "observed_at": "2026-11-09T10:00:00+08:00",
    "usage_note": "格式演示，正式发布前核对原文与适用条件。"
  },
  "mode": "new",
  "servings": 1,
  "ingredients": [
    {"food_key": "tofu", "name": "豆腐", "quantity": "200", "unit": "g"}
  ],
  "steps": ["按审核后的原始配方操作。"],
  "substitution_notes": [],
  "known_allergens": ["大豆"],
  "allergen_review_complete": false,
  "missing_fields": ["reviewed_steps"],
  "tags": ["清蒸"]
}
```

## ③膳食指南的 metadata 示例

此例展示指南来源和适用范围的结构，入库前由 A 核对具体段落并补齐审核记录。

```json
{
  "kind": "guideline",
  "source": {
    "source_ref": "diet_guide_2022",
    "kind": "knowledge",
    "title": "中国居民膳食指南2022公开说明",
    "version": "2022",
    "publisher": "中国营养学会",
    "public_url": "https://dg.cnsoc.org/index.html",
    "observed_at": "2026-11-09T10:00:00+08:00",
    "usage_note": "核对原文和使用条件后按条目引用。"
  },
  "topic": "food_variety",
  "applicable_populations": ["符合原文适用范围的一般人群"],
  "excluded_populations": [],
  "applicability_notes": "具体人群范围在发布前核对原始条款。",
  "advice": "日常饮食注意食物种类的多样搭配。",
  "tags": ["食物搭配"]
}
```

## 导入、检索与引用约定

1. A 整理原文和使用条件，按自然段或完整配方生成条目。食材、份量、步骤和适用条件随片段一起保留。资料版本、切分方式或内容变化时生成新版本，既有已审核片段保持可追溯。
2. 后续导入器先校验 `KnowledgeChunk`，按 `metadata.kind` 路由到对应集合。相同 `chunk_id` 和相同内容可重试，已有 ID 对应的正文、元数据或向量变化时要求更新资料版本。状态和审核记录由 A 的发布流程管理。
3. 分批导入先使用 `draft`，整份资料完成校验和索引后再审核发布。A 维护允许检索的资料版本清单，发布切换指向完整版本。未来导入器需要处理发布中断和重试，Milvus 多行操作的原子性由应用流程控制。
4. 检索绑定目标集合、`status == "approved"`、当前资料版本和当前 `embedding_profile`。文档和查询向量使用同一模型与版本，返回正文、元数据和引用 ID。
5. 返回给③④的 `SourceRef.source_ref` 取 `chunk_id`，`kind` 为 `knowledge`，标题和版本取原资料，`observed_at` 为本次检索时间，`evidence_refs` 包含原 `source_ref`。这样提案的引用能定位到当时使用的具体片段。
6. ④采用的片段进入提案 `sources` 和对应选项的 `source_refs`，经独立复核、用户确认后随 `option_snapshot` 保留。③用指南解释通用建议，画像变更草稿保留用户原话，实际设置通过既有确认流程保存。

上述模型为暂定 v0.1。开发中发现更合理的字段、切分或索引方案随时提出，由 A 统一更新本目录的规范、数据库配置和调用方。
