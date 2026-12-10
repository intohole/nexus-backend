"""限流中间件 — 会话级消息频率治理, 防止单会话过量消耗 LLM 配额。
vendor: 冻结自 nexus-backend@8a9cb85^ nexus/chat（2026-11-26 退役轮）；禁就地演化，仅安全修；WisePath chatkit 现代化挂账业务线轮。"""

from __future__ import annotations

from datetime import timedelta

from nexus.chatkit.context import ChatContext
from nexus.chatkit.middleware.base import BaseChatMiddleware
from nexus.chatkit.models import _utcnow
from nexus.chatkit.store import ChatStore
from nexus.errors import RateLimitError


class RateLimitMiddleware(BaseChatMiddleware):
    def __init__(self, store: ChatStore, max_messages: int = 30, window_seconds: int = 3600) -> None:
        self._store = store
        self._max_messages = max_messages
        self._window_seconds = window_seconds

    async def before(self, context: ChatContext) -> None:
        cutoff = _utcnow() - timedelta(seconds=self._window_seconds)
        count = await self._store.count_messages_since(context.conversation.id, cutoff)
        if count >= self._max_messages:
            raise RateLimitError(
                f"会话发送过于频繁(近{self._window_seconds // 60}分钟内已{self._max_messages}条), 请稍后再试",
                details={"max_messages": self._max_messages, "window_seconds": self._window_seconds},
            )

__all__ = [
    "RateLimitMiddleware",
]
