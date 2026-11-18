"""RAG 独立数据结构；不依赖 analysis.schemas，避免循环导入。"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, field_serializer, model_validator

from fridge_agents.errors import AgentError


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class KnowledgeSource(Model):
    source_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: HttpUrl
    version: str = Field(min_length=1)
    locator: str = Field(min_length=1, description="章节、表格行或页码")

    @field_serializer("url")
    def serialize_url(self, value: HttpUrl) -> str:
        """检索来源随图状态写入 checkpoint 时使用字符串表示。"""
        return str(value)


class Conditions(Model):
    # 空名单表示通用指南；其余字段 null 表示该指南不按该字段限制。
    food_names: list[str] = Field(default_factory=list)
    food_state: Literal["raw", "cooked", "packaged"] | None = None
    storage: Literal["fridge", "freezer", "room"] | None = None
    opened: bool | None = Field(default=None, strict=True)
    min_temperature_c: Decimal | None = Field(default=None, allow_inf_nan=False)
    max_temperature_c: Decimal | None = Field(default=None, allow_inf_nan=False)
    product_sku: str | None = None

    @model_validator(mode="after")
    def valid_temperature(self):
        if (self.min_temperature_c is not None and self.max_temperature_c is not None
                and self.min_temperature_c > self.max_temperature_c):
            raise ValueError("温度范围颠倒")
        return self


class KnowledgeSection(Model):
    section_id: str = Field(min_length=1, pattern=r"^[a-zA-Z0-9_-]+$")
    title: str = Field(min_length=1, max_length=200)
    text: str | None = Field(default=None, min_length=1)
    text_path: str | None = None
    conditions: Conditions
    source: KnowledgeSource

    @model_validator(mode="after")
    def one_text_source(self):
        if (self.text is None) == (self.text_path is None):
            raise ValueError("必须且只能提供 text 或工作区内 text_path")
        return self


class KnowledgeCorpus(Model):
    mode: Literal["reference", "fixture"] = "reference"
    sections: list[KnowledgeSection] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def unique_sections(self):
        if len({s.section_id for s in self.sections}) != len(self.sections):
            raise ValueError("文档章节 ID 重复")
        return self


class TextChunk(Model):
    chunk_id: str
    title: str
    text: str = Field(min_length=1, max_length=2000)
    conditions: Conditions
    source: KnowledgeSource


class EmbeddingSpec(Model):
    provider: str = "bailian"
    model: str = "qwen3.7-text-embedding-flash"
    dimensions: int = Field(default=1024, ge=1, le=4096, strict=True)
    endpoint: str
    document_type: str = "document"
    query_type: str = "query"
    query_instruction: str = "Retrieve food storage guidance matching the food and its stated conditions."
    encoding_version: str = "food-guidance-v1"


class VectorEntry(Model):
    chunk: TextChunk
    vector: list[Annotated[float, Field(strict=True, allow_inf_nan=False)]] = Field(min_length=1)


class VectorIndex(Model):
    format_version: Literal[1] = 1
    mode: Literal["reference", "fixture"]
    embedding: EmbeddingSpec
    corpus_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    created_at: AwareDatetime
    entries: list[VectorEntry] = Field(min_length=1, max_length=10000)

    @model_validator(mode="after")
    def consistent_vectors(self):
        from fridge_agents.analysis.rag.vectors import validate_vector
        if len({e.chunk.chunk_id for e in self.entries}) != len(self.entries):
            raise ValueError("索引含重复片段 ID")
        for entry in self.entries:
            validate_vector(entry.vector, self.embedding.dimensions)
        return self


class RetrievalQuery(Model):
    food_name: str = Field(min_length=1, max_length=255)
    question: str = Field(min_length=1, max_length=2000)
    food_state: Literal["raw", "cooked", "packaged"] | None = None
    storage: Literal["fridge", "freezer", "room"] | None = None
    temperature_c: Decimal | None = Field(default=None, allow_inf_nan=False)
    opened: bool | None = Field(default=None, strict=True)
    product_sku: str | None = None


class SearchHit(Model):
    chunk: TextChunk
    score: float = Field(ge=-1, le=1, allow_inf_nan=False)


class SearchResult(Model):
    mode: Literal["reference", "fixture"]
    hits: list[SearchHit] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)


class Selection(Model):
    chunk_id: str = Field(min_length=1)
    quote: str = Field(min_length=12, max_length=2000)


class AnswerSelection(Model):
    selections: list[Selection] = Field(max_length=5)


class Citation(Model):
    chunk_id: str
    quote: str
    source: KnowledgeSource
    score: float


class RagResult(Model):
    status: Literal["answered", "needs_input", "no_evidence", "error"]
    mode: Literal["reference", "fixture"]
    embedding_model: str
    generation_model: str | None = None
    generation_request_id: str | None = None
    answer: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    retrieved_chunk_ids: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    error: AgentError | None = None
    notice: str = "文档参考不等于实际安全鉴定；数值计算和具体日期仍由结构化资料及规则处理。"
