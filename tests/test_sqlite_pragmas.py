from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.sqlite_pragmas import install_sqlite_pragmas, register_sqlite_pragmas


def test_install_defaults_apply_wal_and_busy_timeout(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "defaults.db")
    install_sqlite_pragmas(conn)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    conn.close()


def test_install_none_disables_statement(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "none.db")
    before = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    install_sqlite_pragmas(conn, journal_mode=None, busy_timeout_ms=None)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal"
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == before
    conn.close()


def test_install_custom_options_full_fidelity(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "custom.db")
    install_sqlite_pragmas(
        conn,
        synchronous="FULL",
        foreign_keys=True,
        wal_autocheckpoint=1000,
        cache_size=-32000,
        temp_store="MEMORY",
        mmap_size=268435456,
    )
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == 1000
    assert conn.execute("PRAGMA cache_size").fetchone()[0] == -32000
    assert conn.execute("PRAGMA temp_store").fetchone()[0] == 2
    assert conn.execute("PRAGMA mmap_size").fetchone()[0] == 268435456
    conn.close()


def test_register_on_sync_engine_applies_per_connection(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path}/sync.db")
    register_sqlite_pragmas(engine, synchronous="NORMAL", foreign_keys=True)
    for _ in range(2):
        with engine.connect() as conn:
            assert int(conn.execute(text("PRAGMA foreign_keys")).scalar() or 0) == 1
            assert int(conn.execute(text("PRAGMA synchronous")).scalar() or 0) == 1
    engine.dispose()


def test_register_on_async_engine_sync_engine(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/async.db")
    register_sqlite_pragmas(engine.sync_engine, foreign_keys=True)

    seen: list[tuple[object, object]] = []

    @event.listens_for(engine.sync_engine, "connect")
    def _capture(dbapi_connection: object, connection_record: object) -> None:
        seen.append((type(dbapi_connection).__name__, connection_record))

    import asyncio

    async def touch() -> None:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("select 1")

    asyncio.run(touch())
    engine.sync_engine.dispose()
    assert seen
    assert seen[0][0] == "AsyncAdapt_aiosqlite_connection"


def test_install_closes_cursor_on_statement_error(tmp_path: Path) -> None:
    class ExplodingCursor:
        def __init__(self) -> None:
            self.closed = False

        def execute(self, statement: str) -> None:
            raise RuntimeError("boom")

        def close(self) -> None:
            self.closed = True

    class ExplodingConnection:
        def __init__(self) -> None:
            self.cursor_obj = ExplodingCursor()

        def cursor(self) -> ExplodingCursor:
            return self.cursor_obj

    conn = ExplodingConnection()
    with pytest.raises(RuntimeError):
        install_sqlite_pragmas(conn, journal_mode="WAL")
    assert conn.cursor_obj.closed


def test_register_noop_for_non_sqlite_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import event as sa_event

    registered: list[object] = []
    real_listens_for = sa_event.listens_for

    def spy(target: object, identifier: str) -> object:
        registered.append(identifier)
        return real_listens_for(target, identifier)

    monkeypatch.setattr(sa_event, "listens_for", spy)

    class FakeDialect:
        name = "postgresql"

    class FakeEngine:
        dialect = FakeDialect()

    register_sqlite_pragmas(FakeEngine())  # type: ignore[arg-type]
    assert registered == []


def test_register_accepts_async_engine_directly(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/direct.db")
    register_sqlite_pragmas(engine, synchronous="NORMAL")
    import asyncio

    async def touch() -> None:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("select 1")

    asyncio.run(touch())
    engine.sync_engine.dispose()
