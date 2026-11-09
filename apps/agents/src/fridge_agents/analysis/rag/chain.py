"""LangChain 检索与回答链；输出引用逐条绑定本次召回的实际原文。"""

import json
from datetime import UTC, datetime
from typing import Protocol

from langchain_core.prompt_values import ChatPromptValue
from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError

from fridge_agents.analysis.rag.prompts import ANSWER_PROMPT
from fridge_agents.analysis.rag.retriever import FoodRetriever
from fridge_agents.analysis.rag.schemas import AnswerSelection, Citation, RagResult, RetrievalQuery
from fridge_agents.analysis.rag.transport import BailianConnection
from fridge_agents.errors import AgentError, AgentFailure
from fridge_agents.vision.providers import ProviderReply, read_completion


class AnswerProvider(Protocol):
    def generate(self, prompt: ChatPromptValue) -> ProviderReply: ...


def query_from_analysis(value) -> RetrievalQuery:
    return RetrievalQuery(food_name=value.food_name,
                          question=value.question or f"{value.food_name}如何保存？请给出适用依据。",
                          food_state=value.food_state, storage=value.storage, opened=value.opened,
                          temperature_c=value.temperature_c, product_sku=value.product_sku)


class BailianAnswerProvider:
    def __init__(self, connection: BailianConnection):
        self.connection = connection
        self.calls: list[dict] = []

    def generate(self, prompt: ChatPromptValue) -> ProviderReply:
        roles = {"system": "system", "human": "user", "ai": "assistant"}
        messages = [{"role": roles[m.type], "content": m.content} for m in prompt.to_messages()]
        raw = self.connection.call("chat", model="qwen3.8-flash", messages=messages)
        reply = read_completion(raw, datetime.now(UTC))
        if reply.model != "qwen3.8-flash":
            raise AgentFailure("MODEL_MISMATCH", "回答模型与指定模型不一致")
        self.calls.append({"request_id": reply.request_id, "model": reply.model, "usage": raw.get("usage", {})})
        return reply


class FoodRagService:
    def __init__(self, retriever: FoodRetriever, provider: AnswerProvider):
        self.retriever, self.provider = retriever, provider
        self.mode = retriever.index.mode

    def invoke(self, query: RetrievalQuery | dict) -> RagResult:
        result = RagResult(status="no_evidence", mode=self.mode,
                           embedding_model=self.retriever.index.embedding.model)
        try:
            query = RetrievalQuery.model_validate(query)
            found = self.retriever.runnable.invoke(query)
            result.missing_fields = found.missing_fields
            result.retrieved_chunk_ids = [h.chunk.chunk_id for h in found.hits]
            if found.missing_fields:
                result.status = "needs_input"
                return result
            if not found.hits:
                return result
            chain = ANSWER_PROMPT | RunnableLambda(self.provider.generate)
            reply = chain.invoke({
                "output_schema": json.dumps(AnswerSelection.model_json_schema(), ensure_ascii=False),
                "query": query.model_dump_json(),
                "evidence": json.dumps([{"chunk_id": h.chunk.chunk_id, "title": h.chunk.title,
                                          "text": h.chunk.text, "conditions": h.chunk.conditions.model_dump(mode="json")}
                                         for h in found.hits], ensure_ascii=False),
            })
            result.generation_model, result.generation_request_id = reply.model, reply.request_id
            selected = AnswerSelection.model_validate_json(reply.content)
            hits, seen = {h.chunk.chunk_id: h for h in found.hits}, set()
            for selection in selected.selections:
                hit = hits.get(selection.chunk_id)
                # 只允许完整段落：防止删掉否定词或条件后“逐字摘录”产生相反结论。
                paragraphs = hit.chunk.text.split("\n\n") if hit else []
                if hit is None or selection.quote not in paragraphs or selection.chunk_id in seen:
                    raise AgentFailure("UNSUPPORTED_CITATION", "模型引用未匹配本次证据的完整段落，已拒绝输出")
                seen.add(selection.chunk_id)
                result.citations.append(Citation(chunk_id=selection.chunk_id, quote=selection.quote,
                                                 source=hit.chunk.source, score=hit.score))
            if result.citations:
                result.answer = "\n\n".join(f"[{i}] {c.quote}" for i, c in enumerate(result.citations, 1))
                result.status = "answered"
            return result
        except AgentFailure as exc:
            result.status, result.error = "error", exc.detail
        except ValidationError:
            result.status = "error"
            result.error = AgentError(code="INVALID_RAG_JSON", message="查询或回答结构不符合 RAG Schema")
        except (OSError, ValueError, KeyError, TypeError):
            result.status = "error"
            result.error = AgentError(code="RAG_PROCESSING_FAILED", message="RAG 索引、检索或响应处理失败")
        # 不返回已经部分验证过的答案，避免调用方忽略整体失败。
        result.answer, result.citations = None, []
        return result
