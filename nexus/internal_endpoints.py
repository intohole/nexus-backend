"""内部端点与健康检查：服务令牌校验、/api/_internal/* 监控端点、/health 与 /readiness。"""
from __future__ import annotations

import hmac
import os

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from nexus.config import NexusConfig
from nexus.context import get_request_id
from nexus.logging import get_logger
from nexus.utils import HealthRegistry

logger = get_logger("nexus.internal")

_default_verifier = None


def _get_default_verifier():
    """verifier 进程级单例：逐请求重建会把 JWKS/验签缓存全打空，内部监控
    端点反而成为对 UC 的稳定压力源（与 ServiceAuthMiddleware 同生命周期）。"""
    global _default_verifier
    if _default_verifier is None:
        from nexus.middleware_auth import build_default_verifier

        _default_verifier = build_default_verifier()
    return _default_verifier


async def require_service_token(request: Request) -> None:
    """内部端点校验：接受 UC 签发的服务 JWT（验签）或过渡期静态 SERVICE_TOKEN。"""
    from fastapi import HTTPException

    supplied: str = request.headers.get("X-Service-Token", "")
    if not supplied:
        from nexus.auth import extract_bearer_token

        supplied = extract_bearer_token(request.headers.get("Authorization")) or ""
    if not supplied:
        raise HTTPException(status_code=401, detail="Invalid service token")

    verifier = _get_default_verifier()
    if verifier.configured and await verifier.verify_service(supplied):
        return

    expected: str = os.environ.get("SERVICE_TOKEN", "")
    if expected and supplied.isascii() and hmac.compare_digest(supplied, expected):
        return

    raise HTTPException(status_code=401, detail="Invalid service token")


def register_internal_endpoints(app: FastAPI) -> None:
    """A4: 在任意 FastAPI app 上注册 /api/_internal/* 端点。

    适用于不使用 nexus.create_app() 但仍需暴露内部监控端点的应用。
    端点强制要求服务令牌（require_service_token），匿名请求一律 401。
    """
    @app.post("/api/_internal/reload-llm", dependencies=[Depends(require_service_token)])
    async def reload_llm(request: Request) -> JSONResponse:
        """P0: 触发 ironman 配置热重载（内部端点）。

        lion 配置变更后，调用此端点立即重置 ironman Bootstrap，
        下次 LLM 调用时会用新配置重建。无需重启应用。
        """
        try:
            from nexus.ironman import reload_ironman
            await reload_ironman()
            return JSONResponse(
                content={"status": "ok", "message": "ironman Bootstrap reloaded"}
            )
        except Exception as exc:
            logger.error("ironman reload failed [req_id=%s]: %s", get_request_id() or "-", exc)
            return JSONResponse(
                status_code=500,
                content={"status": "error", "message": "ironman reload failed，详见服务日志"},
            )

    @app.get("/api/_internal/llm-metrics", dependencies=[Depends(require_service_token)])
    async def llm_metrics_endpoint(request: Request) -> JSONResponse:
        """A4.1: 暴露 LLM 调用 metrics（内部端点）。

        返回 latency / tokens / error 维度的聚合指标，按 app/model 分解。
        供 miniDeploy 监控聚合或人工排查 LLM 调用健康度。
        """
        from nexus.llm_metrics import get_llm_metrics
        return JSONResponse(content=get_llm_metrics().snapshot())

    @app.get("/api/_internal/llm-circuit", dependencies=[Depends(require_service_token)])
    async def llm_circuit_endpoint(request: Request) -> JSONResponse:
        """A4.2: 暴露 LLM 熔断器状态（内部端点，r227 换核为通道级聚合）。

        返回 {circuits: {provider: {state, metrics, config}}}——每条 provider
        通道独立闸（closed/open/half_open）+ 连续失败/成功计数 + 配置。
        供监控告警：单通道 open 只代表该通道故障，其余通道不受扰。
        """
        from nexus.circuit_breaker import all_llm_circuits
        return JSONResponse(content={"circuits": all_llm_circuits()})

    @app.get("/api/_internal/metrics", dependencies=[Depends(require_service_token)])
    async def request_metrics_endpoint(request: Request) -> JSONResponse:
        """S158: 暴露请求级指标一站式读数（内部端点）。

        requests=窗口读数（1h/24h/累计，sqlite 持久化重启不清零），
        llm=LLMMetrics snapshot（同 llm-metrics 端点）。供 sentinel 拉取聚合。
        """
        from nexus.config import get_settings
        from nexus.llm_metrics import get_llm_metrics
        from nexus.request_metrics import get_request_metrics
        metrics = get_request_metrics()
        try:
            window_1h: dict[str, object] = metrics.window(hours=1)
        except Exception:
            window_1h = {}
        try:
            window_24h: dict[str, object] = metrics.window(hours=24)
        except Exception:
            window_24h = {}
        return JSONResponse(content={
            "app": get_settings().app_name,
            "requests": {
                "window_1h": window_1h,
                "window_24h": window_24h,
                "total": metrics.snapshot_total(),
            },
            "llm": get_llm_metrics().snapshot(),
        })


def setup_health_check(
    app: FastAPI,
    registry: HealthRegistry,
    config: NexusConfig,
) -> None:
    @app.get("/health")
    async def health_check() -> dict[str, object]:
        return {
            "status": "healthy",
            "app": config.app_name,
            "version": config.app_version,
        }

    @app.get("/readiness")
    async def readiness_check() -> JSONResponse:
        checks: dict[str, bool] = await registry.run_all()
        all_healthy: bool = all(checks.values()) if checks else True
        status_code: int = 200 if all_healthy else 503
        return JSONResponse(
            status_code=status_code,
            content={
                "status": "ready" if all_healthy else "not ready",
                "checks": checks,
            },
        )

    async def _metrics_degraded_check() -> bool:
        from nexus.fastapi_setup import METRICS_DEGRADED

        return not METRICS_DEGRADED

    registry.register("metrics_degraded", _metrics_degraded_check)

    register_internal_endpoints(app)

__all__ = ["require_service_token"]
