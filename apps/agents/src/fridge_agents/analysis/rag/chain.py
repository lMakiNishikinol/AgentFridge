"""LangChain 检索与回答链；输出引用逐条绑定本次召回的实际原文。

回答生成默认用 DeepSeek（`DeepSeekAnswerProvider`，`RAG_ANSWER_PROVIDER=deepseek`），
向量化/嵌入仍由百炼负责，索引与 `RAG_EMBEDDING_*` 不变；`RAG_ANSWER_PROVIDER=bailian`
可显式回退旧 `BailianAnswerProvider`。
"""

import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Protocol

import httpx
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


# ---------------------------------------------------------------- 回答生成：DeepSeek
# 本段只替换“问答生成”。向量化/嵌入仍走百炼 `BailianEmbeddings`，索引文件与
# `RAG_EMBEDDING_*` 一律不动；旧 `BailianAnswerProvider` 保留，供显式回退。

# 回答模型切换点：显式配置，默认 deepseek；两个装配点（deploy/factory.py 与 cli.py）都读它。
ANSWER_PROVIDER_ENV = "RAG_ANSWER_PROVIDER"
PROVIDER_DEEPSEEK = "deepseek"
PROVIDER_BAILIAN = "bailian"
ANSWER_PROVIDERS = (PROVIDER_DEEPSEEK, PROVIDER_BAILIAN)

DEEPSEEK_DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_DEFAULT_MODEL = "deepseek-flash"
DEEPSEEK_CHAT_PATH = "/chat/completions"
DEEPSEEK_TEMPERATURE = 0.1
DEEPSEEK_DEFAULT_TIMEOUT = 120.0
DEEPSEEK_ENV_BASE_URL = "DEEPSEEK_BASE_URL"
DEEPSEEK_ENV_MODEL = "DEEPSEEK_MODEL"
DEEPSEEK_ENV_API_KEY = "DEEPSEEK_API_KEY"
DEEPSEEK_ENV_TIMEOUT = "DEEPSEEK_TIMEOUT"

# 状态码决定可识别的失败；不回传提供方正文，避免夹带认证值或用户数据。
DEEPSEEK_STATUS_ERRORS = {
    400: ("INVALID_MODEL_REQUEST", "模型参数不受支持或请求无效"),
    401: ("AUTH_FAILED", "回答模型认证无效或已过期"),
    402: ("QUOTA_EXCEEDED", "账号余额不足"),
    403: ("ACCESS_DENIED", "账号无权调用该模型"),
    404: ("MODEL_NOT_AVAILABLE", "模型名或接口路径不存在"),
    422: ("INVALID_MODEL_REQUEST", "模型请求参数不符合接口规范"),
    429: ("RATE_LIMITED", "调用限流或账号配额不足"),
}


def _env_text(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    return None if value is None or not str(value).strip() else str(value).strip()


def _env_timeout(env: Mapping[str, str]) -> float:
    raw = _env_text(env, DEEPSEEK_ENV_TIMEOUT)
    if raw is None:
        return DEEPSEEK_DEFAULT_TIMEOUT
    try:
        value = float(raw)
    except ValueError as exc:
        raise AgentFailure("RAG_ANSWER_CONFIG_INVALID", f"{DEEPSEEK_ENV_TIMEOUT} 必须是数字") from exc
    if value <= 0:
        raise AgentFailure("RAG_ANSWER_CONFIG_INVALID", f"{DEEPSEEK_ENV_TIMEOUT} 必须大于 0")
    return value


class DeepSeekAnswerProvider:
    """DeepSeek 的 OpenAI 兼容回答生成；检索与向量化不经过本类。

    与 `BailianAnswerProvider` 的关键差异：

    - **不校验“返回模型 == 请求模型”**。DeepSeek 实测会把 `deepseek-chat` 之类别名映射成
      `deepseek-flash`，严格相等会把正常响应判成失败；这里只要求 `model` 是非空字符串
      （由 `read_completion` 保证）。
    - 密钥缺失在构造阶段就失败（fail-closed），不回落到百炼或占位值。
    - 每次成功调用追加 `calls` 记录，供现有用量统计继续读取。
    """

    provider = PROVIDER_DEEPSEEK
    _role_names = {"system": "system", "human": "user", "ai": "assistant"}

    def __init__(self, base_url: str = DEEPSEEK_DEFAULT_BASE_URL, api_key: str = "",
                 *, model: str = DEEPSEEK_DEFAULT_MODEL, timeout: float = DEEPSEEK_DEFAULT_TIMEOUT,
                 client: httpx.Client | None = None):
        if not isinstance(base_url, str) or not base_url.strip().startswith(("http://", "https://")):
            raise AgentFailure("RAG_ANSWER_CONFIG_INVALID", f"{DEEPSEEK_ENV_BASE_URL} 必须是 http(s) 地址")
        if not isinstance(model, str) or not model.strip():
            raise AgentFailure("RAG_ANSWER_CONFIG_INVALID", "回答模型名不能为空")
        if not isinstance(api_key, str) or not api_key.strip():
            raise AgentFailure("RAG_ANSWER_KEY_MISSING",
                               f"缺少必需环境变量 {DEEPSEEK_ENV_API_KEY}，回答生成不回落到其它提供方")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise AgentFailure("RAG_ANSWER_CONFIG_INVALID", "回答模型超时必须为正数")
        self.endpoint = base_url.strip().rstrip("/") + DEEPSEEK_CHAT_PATH
        self.model = model.strip()
        self.timeout = float(timeout)
        self._api_key = api_key.strip()
        self._client = client
        self.calls: list[dict] = []

    def __repr__(self) -> str:
        # 密钥不进 repr、不进日志。
        return f"DeepSeekAnswerProvider(model={self.model!r}, endpoint={self.endpoint!r})"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None,
                 *, client: httpx.Client | None = None) -> "DeepSeekAnswerProvider":
        values = os.environ if env is None else env
        api_key = _env_text(values, DEEPSEEK_ENV_API_KEY)
        if api_key is None:
            raise AgentFailure("RAG_ANSWER_KEY_MISSING",
                               f"缺少必需环境变量 {DEEPSEEK_ENV_API_KEY}，回答生成不回落到其它提供方")
        return cls(_env_text(values, DEEPSEEK_ENV_BASE_URL) or DEEPSEEK_DEFAULT_BASE_URL, api_key,
                   model=_env_text(values, DEEPSEEK_ENV_MODEL) or DEEPSEEK_DEFAULT_MODEL,
                   timeout=_env_timeout(values), client=client)

    def generate(self, prompt: ChatPromptValue) -> ProviderReply:
        body = {
            "model": self.model,
            "messages": [{"role": self._role_names[m.type], "content": m.content} for m in prompt.to_messages()],
            "stream": False,
            "temperature": DEEPSEEK_TEMPERATURE,
        }
        raw = self._post(body)
        # 这里刻意不做 model 严格相等校验：别名映射后的 model 原样记录，便于核对服务端实际模型。
        reply = read_completion(raw, datetime.now(UTC))
        self.calls.append({"request_id": reply.request_id, "model": reply.model, "usage": raw.get("usage", {})})
        return reply

    def _post(self, body: dict) -> dict:
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        client = self._client or httpx.Client(timeout=self.timeout)
        try:
            response = client.post(self.endpoint, json=body, headers=headers, timeout=self.timeout)
        except httpx.TimeoutException as exc:
            raise AgentFailure("MODEL_TIMEOUT", "回答模型调用超时") from exc
        except httpx.HTTPError as exc:
            raise AgentFailure("MODEL_HTTP_ERROR", "回答模型网络连接失败") from exc
        finally:
            if self._client is None:
                client.close()
        return self._completion(response)

    @staticmethod
    def _completion(response: httpx.Response) -> dict:
        if response.status_code >= 400:
            code, message = DEEPSEEK_STATUS_ERRORS.get(
                response.status_code,
                ("MODEL_UPSTREAM_ERROR", "回答模型上游服务异常") if response.status_code >= 500
                else ("MODEL_HTTP_ERROR", f"回答模型接口返回 HTTP {response.status_code}"))
            raise AgentFailure(code, message)
        try:
            body = response.json()
        except ValueError as exc:
            raise AgentFailure("MODEL_API_ERROR", "回答模型接口响应不是有效 JSON") from exc
        if not isinstance(body, dict):
            raise AgentFailure("INVALID_PROVIDER_RESPONSE", "回答模型未返回有效的对话完成响应")
        return body


def answer_provider(env: Mapping[str, str] | None = None, *, connection=None,
                    client: httpx.Client | None = None) -> AnswerProvider:
    """按 `RAG_ANSWER_PROVIDER` 显式选择回答模型：deepseek（默认）或 bailian。

    切换点集中在这里，装配处不再各自决定模型；`bailian` 必须显式指定，不会因为缺
    `DEEPSEEK_API_KEY` 就悄悄回退，避免“以为换了模型其实没换”。
    """
    values = os.environ if env is None else env
    name = (_env_text(values, ANSWER_PROVIDER_ENV) or PROVIDER_DEEPSEEK).lower()
    if name == PROVIDER_DEEPSEEK:
        return DeepSeekAnswerProvider.from_env(values, client=client)
    if name == PROVIDER_BAILIAN:
        if connection is None:
            raise AgentFailure("RAG_ANSWER_CONFIG_INVALID", "选择 bailian 回答时必须提供百炼连接")
        return BailianAnswerProvider(connection)
    raise AgentFailure("RAG_ANSWER_CONFIG_INVALID",
                       f"{ANSWER_PROVIDER_ENV} 只支持 {'/'.join(ANSWER_PROVIDERS)}，收到 {name!r}")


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
