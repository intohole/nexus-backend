"""LLM 调用指标收集器（A4.1）。

进程内单例 + 线程安全字典聚合，记录 latency / tokens / error / model 维度指标。
通过 /api/_internal/llm-metrics 端点暴露 JSON，供 miniDeploy 监控聚合。

设计决策：
- 不引入 prometheus_client（避免新依赖 + 多进程兼容问题）
- 后续如需 Prometheus 接入，写 adapter 转换 snapshot() 即可
"""
from __future__ import annotations

import time
from collections import defaultdict
from contextlib import asynccontextmanager
from threading import Lock
from typing import Optional

from nexus.logging import get_logger
from nexus.metrics_store import MetricsStore
from nexus.request_metrics import default_db_path

logger = get_logger("nexus.llm_metrics")

LLM_FLUSH_INTERVAL_S: int = 300


class LLMMetrics:
    """进程内 LLM 调用指标收集器（单例）。"""

    _instance: Optional["LLMMetrics"] = None
    _singleton_lock: Lock = Lock()

    def __new__(cls) -> "LLMMetrics":
        if cls._instance is None:
            with cls._singleton_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._init()
                    cls._instance._restore_from_store()
        return cls._instance

    def _init(self) -> None:
        self._call_lock: Lock = Lock()
        self._calls: int = 0
        self._errors: int = 0
        self._total_latency: float = 0.0
        self._total_tokens: int = 0
        self._total_cost_usd: float = 0.0
        self._cached_tokens: int = 0
        self._by_app: dict[str, dict[str, float]] = defaultdict(
            lambda: {"calls": 0, "errors": 0, "tokens": 0, "latency": 0.0, "cost_usd": 0.0}
        )
        self._by_model: dict[str, dict[str, float]] = defaultdict(
            lambda: {"calls": 0, "errors": 0, "tokens": 0, "latency": 0.0, "cost_usd": 0.0}
        )
        self._by_feature: dict[str, dict[str, float]] = defaultdict(
            lambda: {"calls": 0, "errors": 0, "tokens": 0, "cached_tokens": 0, "latency": 0.0, "cost_usd": 0.0}
        )
        self._by_status: dict[str, int] = defaultdict(int)
        self._store: Optional[MetricsStore] = None
        self._last_flush_at: float = 0.0

    def _ensure_store(self) -> Optional[MetricsStore]:
        if self._store is None:
            import os

            path: str = default_db_path()
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            self._store = MetricsStore(path)
        return self._store

    def configure_store(self, db_path: str) -> None:
        self._store = MetricsStore(db_path)
        self._restore_from_store()

    def _restore_from_store(self) -> None:
        store: Optional[MetricsStore] = self._ensure_store()
        if store is None:
            return
        try:
            payload = store.load_totals("llm")
        except Exception:
            return
        if not payload:
            return
        with self._call_lock:
            self._calls = int(payload.get("calls", 0))
            self._errors = int(payload.get("errors", 0))
            self._total_latency = float(payload.get("total_latency", 0.0))
            self._total_tokens = int(payload.get("total_tokens", 0))
            self._total_cost_usd = float(payload.get("total_cost_usd", 0.0))
            self._cached_tokens = int(payload.get("cached_tokens", 0))
            self._by_app = defaultdict(
                lambda: {"calls": 0, "errors": 0, "tokens": 0, "latency": 0.0, "cost_usd": 0.0},
                {k: dict(v) for k, v in payload.get("by_app", {}).items()},
            )
            self._by_model = defaultdict(
                lambda: {"calls": 0, "errors": 0, "tokens": 0, "latency": 0.0, "cost_usd": 0.0},
                {k: dict(v) for k, v in payload.get("by_model", {}).items()},
            )
            self._by_feature = defaultdict(
                lambda: {"calls": 0, "errors": 0, "tokens": 0, "cached_tokens": 0, "latency": 0.0, "cost_usd": 0.0},
                {k: dict(v) for k, v in payload.get("by_feature", {}).items()},
            )
            self._by_status = defaultdict(int, payload.get("by_status", {}))

    def flush_to_store(self) -> None:
        store: Optional[MetricsStore] = self._ensure_store()
        if store is None:
            return
        with self._call_lock:
            payload: dict[str, object] = {
                "calls": self._calls,
                "errors": self._errors,
                "total_latency": self._total_latency,
                "total_tokens": self._total_tokens,
                "total_cost_usd": self._total_cost_usd,
                "cached_tokens": self._cached_tokens,
                "by_app": {k: dict(v) for k, v in self._by_app.items()},
                "by_model": {k: dict(v) for k, v in self._by_model.items()},
                "by_feature": {k: dict(v) for k, v in self._by_feature.items()},
                "by_status": dict(self._by_status),
            }
        try:
            store.save_totals("llm", payload)
        except Exception:
            pass

    def _maybe_flush(self, now: float) -> None:
        if now - self._last_flush_at >= LLM_FLUSH_INTERVAL_S:
            self._last_flush_at = now
            self.flush_to_store()

    def record(
        self,
        app_name: str,
        model: str,
        latency: float,
        tokens: int = 0,
        error: Optional[str] = None,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
        feature: str = "",
    ) -> None:
        """记录一次 LLM 调用。

        Args:
            app_name: 应用名（来自 get_init_app_name()）
            model: 模型名（来自 response.model）
            latency: 调用耗时（秒）
            tokens: token 用量（来自 response.usage.total_tokens）
            error: 错误类型名（None 表示成功）
            cached_tokens: 前缀缓存命中 token 数（来自 response.usage.cached_tokens）
            cost_usd: 估算成本（美元，来自 response.cost_usd）
            feature: 功能标签（业务仓按调用环节打标，如 page_gen/page_judge）。
                复合串按首个冒号粗化聚合（"page_gen:deck7" -> "page_gen"），
                保证 _by_feature 键有界；空串不入 by_feature 维度。
        """
        with self._call_lock:
            self._calls += 1
            self._total_latency += latency
            self._total_tokens += tokens
            self._total_cost_usd += cost_usd
            self._cached_tokens += cached_tokens
            if error:
                self._errors += 1
                self._by_status[error] += 1

            app_stats = self._by_app[app_name]
            app_stats["calls"] += 1
            app_stats["latency"] += latency
            app_stats["tokens"] += tokens
            app_stats["cost_usd"] += cost_usd
            if error:
                app_stats["errors"] += 1

            model_stats = self._by_model[model]
            model_stats["calls"] += 1
            model_stats["latency"] += latency
            model_stats["tokens"] += tokens
            model_stats["cost_usd"] += cost_usd
            if error:
                model_stats["errors"] += 1

            coarse: str = feature.split(":", 1)[0] if feature else ""
            if coarse:
                feat_stats = self._by_feature[coarse]
                feat_stats["calls"] += 1
                feat_stats["latency"] += latency
                feat_stats["tokens"] += tokens
                feat_stats["cached_tokens"] += cached_tokens
                feat_stats["cost_usd"] += cost_usd
                if error:
                    feat_stats["errors"] += 1
            flush_due: bool = time.monotonic() - self._last_flush_at >= LLM_FLUSH_INTERVAL_S
        if flush_due:
            self._maybe_flush(time.monotonic())

    def snapshot(self) -> dict[str, object]:
        """返回当前指标的快照（JSON 可序列化）。"""
        with self._call_lock:
            avg_latency: float = self._total_latency / self._calls if self._calls else 0.0
            error_rate: float = round(self._errors / self._calls, 4) if self._calls else 0.0
            return {
                "total_calls": self._calls,
                "total_errors": self._errors,
                "total_tokens": self._total_tokens,
                "total_cost_usd": round(self._total_cost_usd, 6),
                "cached_tokens": self._cached_tokens,
                "cache_hit_rate": round(self._cached_tokens / self._total_tokens, 4) if self._total_tokens else 0.0,
                "avg_latency_ms": round(avg_latency * 1000, 2),
                "error_rate": error_rate,
                "by_app": {k: dict(v) for k, v in self._by_app.items()},
                "by_model": {k: dict(v) for k, v in self._by_model.items()},
                "by_feature": {k: dict(v) for k, v in self._by_feature.items()},
                "by_status": dict(self._by_status),
            }

    def reset(self) -> None:
        """重置所有指标（仅用于测试）。"""
        with self._call_lock:
            self._init()


def get_llm_metrics() -> LLMMetrics:
    """获取 LLM 指标收集器单例。"""
    return LLMMetrics()


@asynccontextmanager
async def llm_telemetry(kind: str, app_name: str, request_id: str, feature: str = ""):
    """LLM 调用遥测上下文：异常时统一记账并按错误类型分级落日志。

    yield (metrics, start)；成功路径由调用方用 metrics 自行记账。
    feature 透传到错误路径记账（成功路径由调用方经 record_usage 传递）。
    """
    metrics = get_llm_metrics()
    start: float = time.monotonic()
    try:
        yield metrics, start
    except Exception as e:
        latency: float = time.monotonic() - start
        error_type: str = type(e).__name__
        metrics.record(app_name, "unknown", latency, tokens=0, error=error_type, feature=feature)
        log_fn = logger.warning if error_type == "CircuitBreakerOpenError" else logger.error
        log_fn(
            "LLM %s failed [req_id=%s, app=%s, latency=%.2fs]: %s",
            kind, request_id, app_name, latency, e,
        )
        raise
