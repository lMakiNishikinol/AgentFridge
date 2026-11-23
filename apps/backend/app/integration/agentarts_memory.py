"""AgentArts 对话记忆的可选、非权威适配。

记忆服务只为对话提供辅助上下文，不是库存、画像或聊天记录的权威来源。
因此本模块在 SDK 缺失或任何云端异常时都 fail-open，绝不阻断聊天主流程。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from threading import Lock
from typing import Any, Protocol

from fastapi import Request

from app.core.config import Settings

logger = logging.getLogger(__name__)

MemoryMessage = Mapping[str, Any]


class _MemoryClient(Protocol):
    def add_messages(self, **kwargs: Any) -> Any: ...

    def get_last_k_messages(self, session_id: str, k: int, space_id: str) -> list[Any]: ...

    def search_memories(self, space_id: str, filters: Any) -> Any: ...


@dataclass(frozen=True)
class _SDKBindings:
    client_type: Callable[..., _MemoryClient]
    text_message_type: Callable[..., Any]
    search_filter_type: Callable[..., Any]


_sdk_log_lock = Lock()
_sdk_missing_logged = False


def _load_agentarts_sdk() -> _SDKBindings | None:
    """仅在启用后的第一次操作中导入可选 SDK。"""

    global _sdk_missing_logged
    try:
        from agentarts.sdk.memory import MemoryClient
        from agentarts.sdk.memory.inner.config import MemorySearchFilter, TextMessage
    except (ImportError, ModuleNotFoundError):
        with _sdk_log_lock:
            if not _sdk_missing_logged:
                logger.warning("未安装 agentarts-sdk，对话记忆已降级为 disabled")
                _sdk_missing_logged = True
        return None
    return _SDKBindings(MemoryClient, TextMessage, MemorySearchFilter)


class ConversationMemory:
    """对 AgentArts Memory 的最小 fail-open 包装。"""

    def __init__(
        self,
        *,
        enabled: bool,
        space_id: str = "",
        api_key: str | None = None,
        sdk_loader: Callable[[], _SDKBindings | None] = _load_agentarts_sdk,
    ) -> None:
        self.enabled = enabled
        self.space_id = space_id
        self._api_key = api_key
        self._sdk_loader = sdk_loader
        self._sdk: _SDKBindings | None = None
        self._client: _MemoryClient | None = None
        self._load_attempted = False
        self._logged_failures: set[str] = set()

    @classmethod
    def from_settings(cls, settings: Settings) -> ConversationMemory:
        api_key = (
            settings.memory_api_key.get_secret_value()
            if settings.memory_api_key is not None
            else None
        )
        return cls(
            enabled=settings.memory_enabled,
            space_id=settings.memory_space_id,
            api_key=api_key,
        )

    def _get_client(self) -> tuple[_MemoryClient, _SDKBindings] | None:
        if not self.enabled:
            return None
        if not self._load_attempted:
            self._load_attempted = True
            self._sdk = self._sdk_loader()
            if self._sdk is None:
                self.enabled = False
                return None
        if self._client is None:
            assert self._sdk is not None
            self._client = self._sdk.client_type(api_key=self._api_key)
        assert self._sdk is not None
        return self._client, self._sdk

    def _ignore_failure(self, operation: str) -> None:
        if operation not in self._logged_failures:
            logger.warning("AgentArts Memory %s 失败，已按非权威数据策略忽略", operation)
            self._logged_failures.add(operation)

    def append(
        self,
        session_id: str,
        messages: Sequence[MemoryMessage],
        *,
        idempotency_key: str | None = None,
    ) -> None:
        """追加对话；失败只丢失辅助记忆，不影响权威聊天流程。"""

        if not messages:
            return
        try:
            loaded = self._get_client()
            if loaded is None:
                return
            client, sdk = loaded
            converted = [
                sdk.text_message_type(
                    **{
                        key: message[key]
                        for key in ("role", "content", "actor_id", "assistant_id", "meta")
                        if key in message
                    }
                )
                for message in messages
            ]
            client.add_messages(
                space_id=self.space_id,
                session_id=session_id,
                messages=converted,
                idempotency_key=idempotency_key,
            )
        except Exception:  # noqa: BLE001 - 非权威记忆必须 fail-open
            self._ignore_failure("append")

    def last_k(self, session_id: str, k: int) -> list[Any]:
        """读取最近消息；禁用或失败时返回空列表。"""

        if k <= 0:
            return []
        try:
            loaded = self._get_client()
            if loaded is None:
                return []
            client, _ = loaded
            return list(client.get_last_k_messages(session_id, k=k, space_id=self.space_id))
        except Exception:  # noqa: BLE001 - 非权威记忆必须 fail-open
            self._ignore_failure("last_k")
            return []

    def search(self, query: str) -> list[Any]:
        """语义检索记忆；禁用或失败时返回空列表。"""

        if not query.strip():
            return []
        try:
            loaded = self._get_client()
            if loaded is None:
                return []
            client, sdk = loaded
            response = client.search_memories(
                self.space_id,
                filters=sdk.search_filter_type(query=query),
            )
            return list(response.results)
        except Exception:  # noqa: BLE001 - 非权威记忆必须 fail-open
            self._ignore_failure("search")
            return []


def get_conversation_memory(request: Request) -> ConversationMemory:
    """FastAPI 可覆盖依赖；同一应用进程复用惰性客户端。"""

    memory = getattr(request.app.state, "conversation_memory", None)
    if memory is None:
        memory = ConversationMemory.from_settings(request.app.state.settings)
        request.app.state.conversation_memory = memory
    return memory
