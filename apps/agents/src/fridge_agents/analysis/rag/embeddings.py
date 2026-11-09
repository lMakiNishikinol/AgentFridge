"""LangChain Embeddings 接口：文档/查询分开编码，严格限制批次与维度。"""

from langchain_core.embeddings import Embeddings

from fridge_agents.analysis.rag.schemas import EmbeddingSpec
from fridge_agents.analysis.rag.transport import BailianConnection
from fridge_agents.analysis.rag.vectors import validate_vector
from fridge_agents.errors import AgentFailure


class BailianEmbeddings(Embeddings):
    def __init__(self, connection: BailianConnection):
        self.connection = connection
        self.spec = EmbeddingSpec(endpoint=connection.inspect()["endpoint"])
        self.calls: list[dict] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self._check_texts(texts)
        vectors = []
        for start in range(0, len(texts), 20):
            vectors.extend(self._embed(texts[start:start + 20], "document"))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        self._check_texts([text])
        return self._embed([text], "query")[0]

    @staticmethod
    def _check_texts(texts):
        if any(not isinstance(text, str) or not text.strip() or len(text) > 4000 for text in texts):
            raise ValueError("嵌入文本必须非空，且每条不超过本模块 4000 字符上限；不会静默截断")

    def _embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        payload = {"model": self.spec.model, "dimensions": self.spec.dimensions,
                   "texts": texts, "text_type": text_type}
        if text_type == "query":
            payload["instruct"] = self.spec.query_instruction
        raw = self.connection.call("embed", **payload)
        try:
            rows = raw.get("output", raw)["embeddings"]
            ordered = {}
            for row in rows:
                index = row.get("text_index", row.get("index"))
                if type(index) is not int or index in ordered:
                    raise ValueError("向量序号无效")
                vector = row["embedding"]
                validate_vector(vector, self.spec.dimensions)
                ordered[index] = vector
            if set(ordered) != set(range(len(texts))):
                raise ValueError("向量数量或序号不匹配")
            usage = raw.get("usage", {})
            self.calls.append({"request_id": raw.get("request_id"), "text_type": text_type,
                               "texts": len(texts), "total_tokens": usage.get("total_tokens")})
            return [ordered[i] for i in range(len(texts))]
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise AgentFailure("INVALID_EMBEDDING_RESPONSE", "向量响应数量、序号、维度或数值不符合要求") from exc
