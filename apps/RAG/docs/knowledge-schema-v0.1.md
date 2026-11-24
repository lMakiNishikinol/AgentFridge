# ③④参考知识的预留规范 v0.1

此文件保留此前的指南及审核发布方案。它与当前菜谱采集库 af_recipes_v1 分开：本轮只初始化菜谱集合，③指南、②保存规则的资料采集和审核发布随后由 A 开发。不得将菜谱采集结果直接当作已审核的保存规则或膳食指南。

如需初始化预留集合，可在 RAG 目录运行 `uv run --env-file .env python init_milvus.py`；该旧入口不负责当前菜谱库。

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
