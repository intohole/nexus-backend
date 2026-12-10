"""nexus.chatkit — 舰队聊天内核单源（r317 自三仓 vendor 副本收归，语义保真 8a9cb85^ 形态）。

统一聊天引擎：Handler/Middleware/Store/Transport/EventBus 五扩展点 + 会话 CRUD + SSE 流式。
业务接入=nexus.chatkit.handler.ChatHandler 协议实现；语义冻结面，现代化由业务仓薄壳断开自演化。
"""

from nexus.chatkit.context import ChatContext
from nexus.chatkit.engine import ChatEngine
from nexus.chatkit.handler import BaseChatHandler
from nexus.chatkit.middleware.cost import CostMiddleware
from nexus.chatkit.middleware.history import HistoryMiddleware
from nexus.chatkit.middleware.rate_limit import RateLimitMiddleware
from nexus.chatkit.middleware.safety import SafetyMiddleware
from nexus.chatkit.middleware.title import TitleMiddleware
from nexus.chatkit.models import ChatConversation
from nexus.chatkit.router import chat_router
from nexus.chatkit.store import LocalChatStore

__all__ = [
    "ChatConversation",
    "ChatContext",
    "ChatEngine",
    "BaseChatHandler",
    "HistoryMiddleware",
    "TitleMiddleware",
    "RateLimitMiddleware",
    "CostMiddleware",
    "SafetyMiddleware",
    "LocalChatStore",
    "chat_router",
]
