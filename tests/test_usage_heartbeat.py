"""usage_heartbeat 计量心跳读数守底（S287）：双时区显式+窗口笔数+stale 判读（r31 时区误诊防复发）。"""
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from nexus.usage_ledger import (
    SessionSource,
    UsageLedgerRow,
    ensure_usage_ledger,
    record_usage,
    usage_heartbeat,
)
from nexus.utils.time import TimeUtils


@pytest_asyncio.fixture()
async def session_source() -> AsyncIterator[tuple[async_sessionmaker, SessionSource]]:
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(ensure_usage_ledger)

    def _source() -> AsyncIterator:
        async def _gen() -> AsyncIterator:
            async with maker() as session:
                yield session
        return _gen()

    yield maker, _source
    await engine.dispose()


@pytest.fixture()
def maker(session_source: tuple[async_sessionmaker, SessionSource]) -> async_sessionmaker:
    return session_source[0]


@pytest.fixture()
def source(session_source: tuple[async_sessionmaker, SessionSource]) -> SessionSource:
    return session_source[1]


@pytest.mark.asyncio()
async def test_heartbeat_fresh_caller_stale_caller(source: SessionSource, maker: async_sessionmaker) -> None:
    await record_usage(source, caller="app.a", task_type="extract", outcome="ok")
    stale = TimeUtils.now_utc() - timedelta(hours=3)
    async with maker() as session:
        session.add(UsageLedgerRow(caller="app.b", task_type="extract",
                                   created_at=stale))
        await session.commit()

    hb = await usage_heartbeat(source, minutes=60)
    assert hb["window_minutes"] == 60
    assert hb["now_utc"] is not None and hb["now_cn"] is not None
    now_dt = hb["now_utc_obj"]
    assert now_dt.tzinfo is not None

    by_caller = {r["caller"]: r for r in hb["callers"]}
    assert set(by_caller) == {"app.a", "app.b"}
    fresh = by_caller["app.a"]
    assert fresh["recent_calls"] == 1
    assert fresh["stale_minutes"] is not None and fresh["stale_minutes"] < 5
    assert fresh["last_created_at_cn"] is not None
    old = by_caller["app.b"]
    assert old["recent_calls"] == 0
    assert old["stale_minutes"] is not None and 175 < old["stale_minutes"] < 185


@pytest.mark.asyncio()
async def test_heartbeat_empty_ledger(source: SessionSource) -> None:
    hb = await usage_heartbeat(source, minutes=30)
    assert hb["window_minutes"] == 30
    assert hb["callers"] == []


@pytest.mark.asyncio()
async def test_heartbeat_invalid_window_raises(source: SessionSource) -> None:
    with pytest.raises(ValueError):
        await usage_heartbeat(source, minutes=0)
