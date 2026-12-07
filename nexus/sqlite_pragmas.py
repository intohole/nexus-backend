"""SQLite PRAGMA 装配单源：连接级 pragma 逐条安装与引擎注册。"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import Engine
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import AsyncEngine

__all__ = ["install_sqlite_pragmas", "register_sqlite_pragmas"]


def install_sqlite_pragmas(
    connection: DBAPIConnection,
    *,
    journal_mode: Optional[str] = "WAL",
    busy_timeout_ms: Optional[int] = 5000,
    synchronous: Optional[str] = None,
    foreign_keys: Optional[bool] = None,
    wal_autocheckpoint: Optional[int] = None,
    cache_size: Optional[int] = None,
    temp_store: Optional[str] = None,
    mmap_size: Optional[int] = None,
) -> None:
    statements: list[str] = []
    if journal_mode is not None:
        statements.append(f"PRAGMA journal_mode={journal_mode}")
    if busy_timeout_ms is not None:
        statements.append(f"PRAGMA busy_timeout={busy_timeout_ms}")
    if synchronous is not None:
        statements.append(f"PRAGMA synchronous={synchronous}")
    if foreign_keys is not None:
        statements.append(f"PRAGMA foreign_keys={'ON' if foreign_keys else 'OFF'}")
    if wal_autocheckpoint is not None:
        statements.append(f"PRAGMA wal_autocheckpoint={wal_autocheckpoint}")
    if cache_size is not None:
        statements.append(f"PRAGMA cache_size={cache_size}")
    if temp_store is not None:
        statements.append(f"PRAGMA temp_store={temp_store}")
    if mmap_size is not None:
        statements.append(f"PRAGMA mmap_size={mmap_size}")
    cursor = connection.cursor()
    try:
        for statement in statements:
            cursor.execute(statement)
    finally:
        cursor.close()


def register_sqlite_pragmas(engine: Engine | AsyncEngine, **options: object) -> None:
    if isinstance(engine, AsyncEngine):
        engine = engine.sync_engine
    if engine.dialect.name != "sqlite":
        return
    from sqlalchemy import event

    def _install(dbapi_connection: DBAPIConnection, connection_record: object) -> None:
        install_sqlite_pragmas(dbapi_connection, **options)

    event.listens_for(engine, "connect")(_install)
