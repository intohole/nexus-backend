"""指标持久化存储：sqlite 窗口行+totals KV（重启恢复单源）。"""
from __future__ import annotations

import json
import threading
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool

_SCHEMA = """
CREATE TABLE IF NOT EXISTS metric_windows (
    app TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    latency_buckets TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (app, window_start)
);
CREATE TABLE IF NOT EXISTS metric_totals (
    key TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
"""


class MetricsStore:
    def __init__(self, db_path: str) -> None:
        self._db_path: str = db_path
        self._lock: threading.Lock = threading.Lock()
        self._engine: Optional[Engine] = None

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = create_engine(
                f"sqlite:///{self._db_path}",
                poolclass=NullPool,
                connect_args={"check_same_thread": False},
            )
            with self._engine.begin() as conn:
                for stmt in (
                    s.strip() for s in _SCHEMA.strip().rstrip(";").split(";")
                ):
                    if stmt:
                        conn.execute(text(stmt))
        return self._engine

    def save_window(
        self,
        app: str,
        window_start: str,
        window_end: str,
        requests: int,
        errors: int,
        buckets: dict[str, int],
    ) -> None:
        with self._lock:
            with self.engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT OR REPLACE INTO metric_windows "
                        "(app, window_start, window_end, requests, errors, latency_buckets) "
                        "VALUES (:app, :window_start, :window_end, :requests, :errors, :buckets)"
                    ),
                    {
                        "app": app,
                        "window_start": window_start,
                        "window_end": window_end,
                        "requests": requests,
                        "errors": errors,
                        "buckets": json.dumps(buckets),
                    },
                )

    def read_windows(self, app: str, since: str) -> list[dict[str, object]]:
        with self._lock:
            with self.engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT window_start, window_end, requests, errors, latency_buckets "
                        "FROM metric_windows WHERE app = :app AND window_end > :since "
                        "ORDER BY window_start"
                    ),
                    {"app": app, "since": since},
                ).fetchall()
        result: list[dict[str, object]] = []
        for window_start, window_end, requests, errors, raw_buckets in rows:
            result.append({
                "app": app,
                "window_start": window_start,
                "window_end": window_end,
                "requests": int(requests),
                "errors": int(errors),
                "buckets": json.loads(raw_buckets),
            })
        return result

    def save_totals(self, key: str, payload: dict[str, object]) -> None:
        with self._lock:
            with self.engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT OR REPLACE INTO metric_totals (key, payload) VALUES (:key, :payload)"
                    ),
                    {"key": key, "payload": json.dumps(payload)},
                )

    def load_totals(self, key: str) -> Optional[dict[str, object]]:
        with self._lock:
            with self.engine.connect() as conn:
                row = conn.execute(
                    text("SELECT payload FROM metric_totals WHERE key = :key"),
                    {"key": key},
                ).fetchone()
        if row is None:
            return None
        return json.loads(row[0])

    def prune(self, before: str) -> None:
        with self._lock:
            with self.engine.begin() as conn:
                conn.execute(
                    text("DELETE FROM metric_windows WHERE window_end < :before"),
                    {"before": before},
                )

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None
