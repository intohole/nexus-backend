"""作业队列指标收集器：进程内计数 + 延迟聚合 + MetricsStore 落盘（对齐 nexus.llm_metrics）。

单例 `get_job_metrics()` 供常驻 worker 进程使用；`snapshot()` 出 JSON 供内部端点/
探针聚合；`flush_to_store()` 把累计值落到 nexus 指标库（key=jobs），与
request_metrics / llm_metrics 同一套机制，接舰队观测面。构造纯内存、无 IO，
仅在 flush/configure_store 时才触碰指标库，避免测试/导入副作用。
"""
from __future__ import annotations

from threading import Lock
from typing import Optional

from nexus.logging import get_logger
from nexus.metrics_store import MetricsStore
from nexus.request_metrics import bucket_for, default_db_path, percentile_from_buckets

logger = get_logger("nexus.job_queue.metrics")

JOB_METRICS_KEY = "jobs"


class JobMetrics:
    def __init__(self, store: Optional[MetricsStore] = None) -> None:
        self._lock: Lock = Lock()
        self._events: dict[str, int] = {}
        self._by_queue: dict[str, dict[str, int]] = {}
        self._by_kind: dict[str, dict[str, int]] = {}
        self._errors: dict[str, int] = {}
        self._latency_sum: float = 0.0
        self._latency_count: int = 0
        self._buckets: dict[str, int] = {}
        self._queue_buckets: dict[str, dict[str, int]] = {}
        self._store: Optional[MetricsStore] = store

    def _ensure_store(self) -> MetricsStore:
        if self._store is None:
            import os

            path = default_db_path()
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            self._store = MetricsStore(path)
        return self._store

    def configure_store(self, db_path: str) -> None:
        self._store = MetricsStore(db_path)

    def record(
        self,
        event: str,
        queue: str,
        kind: str = "",
        latency: float = 0.0,
        error: str = "",
    ) -> None:
        with self._lock:
            self._events[event] = self._events.get(event, 0) + 1
            queue_stats = self._by_queue.setdefault(queue, {})
            queue_stats[event] = queue_stats.get(event, 0) + 1
            if kind:
                kind_stats = self._by_kind.setdefault(kind, {})
                kind_stats[event] = kind_stats.get(event, 0) + 1
            if event == "succeeded":
                self._latency_sum += float(latency)
                self._latency_count += 1
                bucket = str(bucket_for(float(latency) * 1000.0))
                self._buckets[bucket] = self._buckets.get(bucket, 0) + 1
                queue_buckets = self._queue_buckets.setdefault(queue, {})
                queue_buckets[bucket] = queue_buckets.get(bucket, 0) + 1
            if event == "failed" and error:
                self._errors[error] = self._errors.get(error, 0) + 1

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            avg_ms = (self._latency_sum / self._latency_count * 1000) if self._latency_count else 0.0
            return {
                "totals": dict(self._events),
                "by_queue": {key: dict(value) for key, value in self._by_queue.items()},
                "by_kind": {key: dict(value) for key, value in self._by_kind.items()},
                "errors": dict(self._errors),
                "avg_success_latency_ms": round(avg_ms, 2),
                "latency_ms": {
                    "p50": round(percentile_from_buckets(self._buckets, 50), 1),
                    "p95": round(percentile_from_buckets(self._buckets, 95), 1),
                    "buckets": dict(self._buckets),
                },
                "by_queue_latency": {
                    queue: {
                        "p50": round(percentile_from_buckets(buckets, 50), 1),
                        "p95": round(percentile_from_buckets(buckets, 95), 1),
                    }
                    for queue, buckets in self._queue_buckets.items()
                },
            }

    def flush_to_store(self) -> bool:
        try:
            store = self._ensure_store()
            store.save_totals(JOB_METRICS_KEY, self.snapshot())
            return True
        except Exception as exc:
            logger.warning("job metrics flush failed: %s", str(exc)[:160])
            return False

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self._by_queue.clear()
            self._by_kind.clear()
            self._errors.clear()
            self._latency_sum = 0.0
            self._latency_count = 0
            self._buckets.clear()
            self._queue_buckets.clear()


_metrics = JobMetrics()


def get_job_metrics() -> JobMetrics:
    return _metrics
