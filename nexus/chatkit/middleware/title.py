"""标题中间件 — 首轮对话自动生成会话标题。
vendor: 冻结自 nexus-backend@8a9cb85^ nexus/chat（2026-11-26 退役轮）；禁就地演化，仅安全修；WisePath chatkit 现代化挂账业务线轮。"""

from __future__ import annotations

from nexus.chatkit.context import ChatContext
from nexus.chatkit.middleware.base import BaseChatMiddleware
from nexus.chatkit.store import ChatStore
from nexus.llm import get_llm_service


class TitleMiddleware(BaseChatMiddleware):
    def __init__(self, store: ChatStore, max_length: int = 20) -> None:
        self._store = store
        self._max_length = max_length

    async def after(self, context: ChatContext, reply: str) -> None:
        if context.conversation.title != context.default_title:
            return
        count = await self._store.count_messages(context.conversation.id)
        if count > 2:
            return
        title = await self._generate_title(context.user_message)
        if title:
            await self._store.update_conversation(context.conversation.id, title=title)

    async def _generate_title(self, user_message: str) -> str:
        try:
            prompt = f"用不超过{self._max_length}个字概括这段对话的主题，只输出标题：\n{user_message}"
            title = await get_llm_service().ask(
                prompt,
                system="你是标题生成器，只输出简短标题，不要标点符号和引号。",
                max_tokens=30,
                task_type='summarize',
            )
            return title.strip()[: self._max_length]
        except Exception:
            return ""

__all__ = [
    "TitleMiddleware",
]
