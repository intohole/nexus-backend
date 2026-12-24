from __future__ import annotations

import sys
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.chatkit import BaseChatHandler, ChatEngine, HistoryMiddleware, LocalChatStore
from nexus.chatkit.context import ChatContext

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def anyio_backend() -> str:
    """单 asyncio 后端钉死（r277，S195 根因清偿）：trio 在场时 pytest-anyio
    对 anyio 测试双后端参数化，收集数随环境漂移 ±119（[trio] 后缀项）——
    跨会话/跨节点收集数对账以同口径差分为准，后端面单源。"""
    return "asyncio"


@pytest.fixture(autouse=True)
def _disable_lion_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试套件默认关闭 Lion SSE 监听，避免单测触发真实网络连接（按需在用例内开启）。"""
    monkeypatch.setenv("NEXUS_LION_WATCH", "0")



class FakeHandler(BaseChatHandler):
    default_title = "测试对话"

    async def stream_reply(self, context: ChatContext, messages: list[dict[str, str]]):
        for chunk in ["你好", "，", "世界"]:
            yield chunk


class MetaHandler(FakeHandler):
    async def on_reply_complete(
        self, context: ChatContext, user_message: str, reply: str
    ) -> dict | None:
        return {"phase": "done", "rounds": 1}


def build_chat(path: str, middlewares, handler: BaseChatHandler | None = None):
    db_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    store = LocalChatStore(db_engine)
    mws = middlewares(store) if callable(middlewares) else middlewares
    chat = ChatEngine(engine=db_engine, store=store, middlewares=mws)
    chat.register("testapp", handler or FakeHandler())
    return db_engine, store, chat


@pytest_asyncio.fixture
async def engine(tmp_path):
    db_engine, store, chat = build_chat(str(tmp_path / "test.db"), lambda s: [HistoryMiddleware(s)])
    yield chat
    await db_engine.dispose()
