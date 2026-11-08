"""先排除条件不匹配资料，再做向量召回；无证据或条件不明时不付费问模型。"""

from pathlib import Path

from langchain_core.embeddings import Embeddings
from langchain_core.runnables import RunnableLambda

from fridge_agents.analysis.rag.schemas import Conditions, RetrievalQuery, SearchHit, SearchResult, VectorIndex
from fridge_agents.analysis.rag.ingest import chunks_digest
from fridge_agents.analysis.rag.vectors import cosine
from fridge_agents.config import Workspace

ALIASES = {"西红柿": "番茄"}


def canonical_name(name: str) -> str:
    return ALIASES.get(name, name)


def applicability(conditions: Conditions, query: RetrievalQuery) -> tuple[bool, list[str]]:
    if conditions.food_names and canonical_name(query.food_name) not in {canonical_name(n) for n in conditions.food_names}:
        return False, []
    missing = []
    for field in ["food_state", "storage", "opened", "product_sku"]:
        expected, actual = getattr(conditions, field), getattr(query, field)
        if expected is not None:
            if actual is None:
                missing.append(field)
            elif actual != expected:
                return False, []
    if conditions.min_temperature_c is not None or conditions.max_temperature_c is not None:
        if query.temperature_c is None:
            missing.append("temperature_c")
        elif ((conditions.min_temperature_c is not None and query.temperature_c < conditions.min_temperature_c)
              or (conditions.max_temperature_c is not None and query.temperature_c > conditions.max_temperature_c)):
            return False, []
    return not missing, missing


class FoodRetriever:
    def __init__(self, index: VectorIndex, embeddings: Embeddings, *, top_k: int = 5, min_score: float = 0.3):
        if index.embedding != embeddings.spec:
            raise ValueError("索引与查询的模型、维度、地域或编码约定不一致，必须重建索引")
        if not 1 <= top_k <= 10 or not -1 <= min_score <= 1:
            raise ValueError("检索参数无效")
        self.index, self.embeddings = index, embeddings
        self.top_k, self.min_score = top_k, min_score
        self.runnable = RunnableLambda(self.search)

    @classmethod
    def load(cls, workspace: Workspace, path: Path, embeddings: Embeddings, *, allow_fixture: bool = False, **kwargs):
        index = VectorIndex.model_validate_json(workspace.inside(path).read_text(encoding="utf-8-sig"))
        if index.mode == "fixture" and not allow_fixture:
            raise ValueError("测试索引不能用于真实查询")
        if chunks_digest([entry.chunk for entry in index.entries]) != index.corpus_sha256:
            raise ValueError("索引正文、条件或来源摘要不匹配，请从资料重新建库")
        return cls(index, embeddings, **kwargs)

    def search(self, value: RetrievalQuery | dict) -> SearchResult:
        query = RetrievalQuery.model_validate(value)
        eligible, missing = [], set()
        for entry in self.index.entries:
            allowed, gaps = applicability(entry.chunk.conditions, query)
            missing.update(gaps)
            if allowed:
                eligible.append(entry)
        result = SearchResult(mode=self.index.mode, missing_fields=sorted(missing))
        # 条件缺失时需要补问；不拿泛化指南替代被排除的特定食品条件。
        if missing or not eligible:
            return result
        description = (f"食品：{canonical_name(query.food_name)}；问题：{query.question}；"
                       f"条件：{query.model_dump_json(exclude={'question', 'food_name'})}")
        vector = self.embeddings.embed_query(description)
        hits = [SearchHit(chunk=entry.chunk, score=cosine(vector, entry.vector)) for entry in eligible]
        result.hits = sorted([h for h in hits if h.score >= self.min_score],
                             key=lambda h: (-h.score, h.chunk.chunk_id))[:self.top_k]
        return result
