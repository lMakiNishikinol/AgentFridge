import os
from pathlib import Path

from pydantic import ConfigDict, Field, HttpUrl, SecretStr, model_validator

from .models import Model, digest

ROOT = Path(__file__).resolve().parents[1]


class Settings(Model):
    model_config = ConfigDict(validate_default=True)

    data_dir: Path = ROOT / "data"
    milvus_uri: str = "http://127.0.0.1:19530"
    milvus_password: SecretStr = SecretStr("")
    database: str = Field(default="agentfridge_rag", pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
    collection: str = Field(default="af_recipes_v2", pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
    nutrition_collection: str = Field(default="af_nutrition_v1", pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
    deepseek_base_url: HttpUrl = "https://api.deepseek.com/v1"
    deepseek_api_key: SecretStr = SecretStr("")
    summary_model: str = "deepseek-flash"
    bailian_base_url: HttpUrl = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    bailian_api_key: SecretStr = SecretStr("")
    embedding_model: str = "text-embedding-v4"
    embedding_revision: str = "bailian-v4-recipe-v1"
    embedding_dim: int = Field(default=1024, ge=2, le=2048)
    api_token: SecretStr = SecretStr("")
    # Two-stage retrieval. `recall_k` must stay above `top_k` or reranking has
    # nothing to reorder; `min_relevance` is a rerank-score floor, not a cosine.
    recall_k: int = Field(default=20, ge=1, le=200)
    min_relevance: float = Field(default=0.20, ge=0, le=1, allow_inf_nan=False)
    rerank_model: str = "gte-rerank-v2"
    rerank_url: HttpUrl = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
    rerank_timeout: float = Field(default=3.0, gt=0, le=30)

    @model_validator(mode="after")
    def official_endpoints(self):
        if not self.data_dir.is_absolute():
            self.data_dir = (ROOT / self.data_dir).resolve()
        legacy_data = ROOT.parent.parent / "RAG" / "data"
        if self.data_dir == ROOT / "data" and not self.data_dir.exists() and legacy_data.is_dir():
            raise ValueError("Existing RAG/data found; migrate it or set RAG_DATA_DIR explicitly")
        if self.nutrition_collection == self.collection:
            raise ValueError("Recipe and nutrition collections must be distinct")
        for url in (self.deepseek_base_url, self.bailian_base_url):
            if url.scheme != "https" or url.username or url.password or url.query or url.fragment:
                raise ValueError("Model endpoint must be an HTTPS base URL without credentials or query")
        if self.deepseek_base_url.host != "api.deepseek.com":
            raise ValueError("DeepSeek credentials are restricted to the official API host")
        host = self.bailian_base_url.host
        if host not in {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com"} and not host.endswith(".maas.aliyuncs.com"):
            raise ValueError("Bailian credentials are restricted to official API hosts")
        rerank_host = self.rerank_url.host
        if self.rerank_url.scheme != "https" or self.rerank_url.username or self.rerank_url.password:
            raise ValueError("Rerank endpoint must be an HTTPS URL without credentials")
        if rerank_host not in {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com"} and not rerank_host.endswith(".maas.aliyuncs.com"):
            raise ValueError("Rerank credentials are restricted to official API hosts")
        if self.recall_k < 1:
            raise ValueError("Recall depth must be positive")
        if not self.milvus_uri.endswith(".db") and not self.milvus_uri.startswith(("http://", "https://")):
            raise ValueError("Milvus URI must be a local .db path or server HTTP(S) endpoint")
        return self

    @classmethod
    def from_env(cls):
        names = {
            "data_dir": "RAG_DATA_DIR", "milvus_uri": "RAG_MILVUS_URI",
            "milvus_password": "RAG_MILVUS_ROOT_PASSWORD", "database": "RAG_MILVUS_DATABASE",
            "collection": "RAG_RECIPE_COLLECTION", "nutrition_collection": "RAG_NUTRITION_COLLECTION",
            "deepseek_base_url": "DEEPSEEK_BASE_URL",
            "deepseek_api_key": "DEEPSEEK_API_KEY", "summary_model": "DEEPSEEK_MODEL",
            "bailian_base_url": "BAILIAN_BASE_URL", "bailian_api_key": "DASHSCOPE_API_KEY",
            "embedding_model": "RAG_EMBEDDING_MODEL", "embedding_revision": "RAG_EMBEDDING_REVISION",
            "embedding_dim": "RAG_EMBEDDING_DIM", "api_token": "RAG_API_TOKEN",
            "recall_k": "RAG_RECALL_K", "min_relevance": "RAG_MIN_RELEVANCE",
            "rerank_model": "RAG_RERANK_MODEL", "rerank_timeout": "RAG_RERANK_TIMEOUT",
        }
        return cls.model_validate({field: os.environ[name] for field, name in names.items() if name in os.environ})

    @property
    def local_milvus(self):
        return self.milvus_uri.endswith(".db")

    @property
    def embedding_profile(self):
        return self.profile_for("recipe-card-v1")

    def profile_for(self, text_format):
        return digest({
            "endpoint": str(self.bailian_base_url).rstrip("/"), "model": self.embedding_model,
            "revision": self.embedding_revision, "dimension": self.embedding_dim,
            "text_format": text_format,
        })
