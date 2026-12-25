"""滑动窗口限流中间件：按客户端维度、路径前缀分档与豁免配置。"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Awaitable, Callable, NamedTuple, Optional, Sequence

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from nexus.config import NexusConfig, get_settings
from nexus.logging import get_logger
from nexus.rate_limit.keys import client_ip, resolve_client_id
from nexus.rate_limit.window import SlidingWindow
from nexus.utils import safe_bool

_LIVE_KEY: str = "http_rate_limit"
_LIVE_INTERVAL_S: float = 60.0
_LIVE_OVERRIDE: dict[str, int] = {}
_live_started: bool = False
_live_task: "asyncio.Task[None] | None" = None


def _live_enabled() -> bool:
    return safe_bool(os.getenv("NEXUS_HTTP_RATE_LIMIT_LIVE", ""), False)


async def _refresh_live_limits() -> None:
    from nexus.lion import get_business_config

    try:
        raw = await get_business_config(_LIVE_KEY)
    except Exception:
        return
    if not isinstance(raw, dict) or not raw or raw.get("success") is False:
        return
    rpm = raw.get("requests_per_minute")
    rph = raw.get("requests_per_hour")
    if isinstance(rpm, int) and rpm > 0:
        _LIVE_OVERRIDE["rpm"] = rpm
    if isinstance(rph, int) and rph >= 0:
        _LIVE_OVERRIDE["rph"] = rph


async def _live_loop() -> None:
    while True:
        await _refresh_live_limits()
        await asyncio.sleep(_LIVE_INTERVAL_S)


def _ensure_live_refresh() -> None:
    global _live_started, _live_task
    if _live_started or not _live_enabled():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _live_started = True
    _live_task = loop.create_task(_live_loop())


def reset_live_override() -> None:
    _LIVE_OVERRIDE.clear()



class PathRule(NamedTuple):
    """路径前缀分档限额：最长前缀优先匹配，未命中任何规则走全局档。"""

    prefix: str
    requests_per_minute: int
    requests_per_hour: int = 0


class LimitInfo(NamedTuple):
    """限流命中信息：limit_response 钩子据此构造自定义 429 响应。"""

    retry_after: int
    limit: int
    remaining: int
    window_seconds: int
    scope: str
    path: str


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        config: Optional[NexusConfig] = None,
        requests_per_minute: Optional[int] = None,
        requests_per_hour: Optional[int] = None,
        exclude_paths: Optional[list[str]] = None,
        key_func: Optional[Callable[[Request], str]] = None,
        route_rules: Optional[Sequence[PathRule]] = None,
        limit_response: Optional[Callable[[Request, LimitInfo], Response]] = None,
        exclude_ips: Optional[Sequence[str]] = None,
    ) -> None:
        """按客户端维度的滑动窗口限流。

        key_func 提供时用其返回值作限流键（支持 ip:app 等复合键），
        缺省按 X-Forwarded-For/客户端 IP；requests_per_hour 传 0 关闭小时窗。
        route_rules 提供路径前缀分档（最长前缀优先），未命中走全局档；
        limit_response 钩子可完全接管 429 响应体（缺省 JSON + 标准头）；
        exclude_ips 提供客户端 IP 前缀豁免（如内网健康检查 "10.100.0."/"127.0.0.1"），
        按 startswith 匹配 XFF 解析结果与直连地址，任一命中即豁免。
        """
        super().__init__(app)
        cfg: NexusConfig = config or get_settings()
        rl_cfg = cfg.rate_limit
        self._rpm: int = (
            requests_per_minute if requests_per_minute is not None else rl_cfg.requests_per_minute
        )
        self._rph: int = (
            requests_per_hour if requests_per_hour is not None else rl_cfg.requests_per_hour
        )
        self._exclude_paths: list[str] = (
            exclude_paths if exclude_paths is not None else rl_cfg.exclude_paths
        )
        self._key_func: Optional[Callable[[Request], str]] = key_func
        self._rules: list[PathRule] = sorted(
            route_rules or [], key=lambda r: len(r.prefix), reverse=True
        )
        self._limit_response = limit_response
        self._exclude_ips: tuple[str, ...] = tuple(exclude_ips or ())
        self._minute_buckets: dict[tuple[str, str], SlidingWindow] = {}
        self._hour_buckets: dict[tuple[str, str], SlidingWindow] = {}
        self._logger = get_logger("nexus.rate_limit")
        self._last_cleanup: float = time.time()
        self._cleanup_interval: int = 300
        self._max_buckets: int = 10000

    def _match_rule(self, path: str) -> Optional[PathRule]:
        for rule in self._rules:
            if path.startswith(rule.prefix):
                return rule
        return None

    def _effective_limits(self, rule: Optional[PathRule]) -> tuple[int, int]:
        if rule is not None:
            return rule.requests_per_minute, rule.requests_per_hour
        return _LIVE_OVERRIDE.get("rpm", self._rpm), _LIVE_OVERRIDE.get("rph", self._rph)

    def _bucket(self, scope_key: str, client_id: str, max_requests: int) -> SlidingWindow:
        key: tuple[str, str] = (scope_key, client_id)
        window: Optional[SlidingWindow] = self._minute_buckets.get(key)
        if window is None or window.max_requests != max_requests:
            window = SlidingWindow(max_requests, 60)
            self._minute_buckets[key] = window
        return window

    def _hour_bucket(self, scope_key: str, client_id: str, max_requests: int) -> SlidingWindow:
        key: tuple[str, str] = (scope_key, client_id)
        window: Optional[SlidingWindow] = self._hour_buckets.get(key)
        if window is None or window.max_requests != max_requests:
            window = SlidingWindow(max_requests, 3600)
            self._hour_buckets[key] = window
        return window

    def _is_excluded(self, path: str, request: Request) -> bool:
        for exclude in self._exclude_paths:
            if path.startswith(exclude):
                return True
        if self._exclude_ips:
            candidates = [client_ip(request)]
            if request.client and request.client.host:
                candidates.append(request.client.host)
            for candidate in candidates:
                for prefix in self._exclude_ips:
                    if candidate.startswith(prefix):
                        return True
        return False

    @staticmethod
    def _route_has_own_limit(request: Request) -> bool:
        """端点已用 rate_limit 装饰器自带限流时跳过全局窗口（与路由级限额共存不叠加）。"""
        from starlette.routing import Match

        app = request.scope.get("app")
        routes = getattr(app, "routes", None)
        if not routes:
            return False
        for route in routes:
            match, _ = route.matches(request.scope)
            if match == Match.FULL:
                handler = getattr(route, "endpoint", None)
                return bool(getattr(handler, "__nexus_rate_limited__", False))
        return False

    def _cleanup_expired(self) -> None:
        now: float = time.time()
        if now - self._last_cleanup < self._cleanup_interval:
            return
        if len(self._minute_buckets) < self._max_buckets and len(self._hour_buckets) < self._max_buckets:
            return
        self._last_cleanup = now
        minute_keys: list[tuple[str, str]] = [
            k for k, v in self._minute_buckets.items()
            if not v._timestamps or (now - v._timestamps[-1]) > 120
        ]
        for k in minute_keys:
            self._minute_buckets.pop(k, None)
        hour_keys: list[tuple[str, str]] = [
            k for k, v in self._hour_buckets.items()
            if not v._timestamps or (now - v._timestamps[-1]) > 7200
        ]
        for k in hour_keys:
            self._hour_buckets.pop(k, None)

    def _reject(self, request: Request, info: LimitInfo) -> Response:
        if self._limit_response is not None:
            return self._limit_response(request, info)
        return JSONResponse(
            status_code=429,
            content={
                "code": 429,
                "message": (
                    "请求太频繁了，请稍后再试"
                    if info.scope == "minute"
                    else "本小时请求次数已达上限，请稍后再试"
                ),
                "error_code": "RATE_LIMIT_EXCEEDED",
            },
            headers={
                "Retry-After": str(info.retry_after),
                "X-RateLimit-Limit": str(info.limit),
                "X-RateLimit-Remaining": str(info.remaining),
                "X-RateLimit-Window": str(info.window_seconds),
            },
        )

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        _ensure_live_refresh()
        if request.method == "OPTIONS":
            return await call_next(request)

        path: str = request.url.path
        if self._is_excluded(path, request):
            return await call_next(request)

        if self._route_has_own_limit(request):
            return await call_next(request)

        client_id: str = resolve_client_id(request, self._key_func)

        self._cleanup_expired()

        rule: Optional[PathRule] = self._match_rule(path)
        scope_key: str = rule.prefix if rule else ""
        rpm, rph = self._effective_limits(rule)

        if rpm > 0:
            minute_window: SlidingWindow = self._bucket(scope_key, client_id, rpm)
            if not await minute_window.is_allowed():
                retry_after: int = minute_window.retry_after()
                self._logger.warning(
                    "Rate limit exceeded (minute): %s on %s", client_id, path
                )
                return self._reject(
                    request,
                    LimitInfo(
                        retry_after, rpm, max(0, rpm - minute_window.current_count()),
                        60, "minute", path,
                    ),
                )

        if rph > 0:
            hour_window: SlidingWindow = self._hour_bucket(scope_key, client_id, rph)
            if not await hour_window.is_allowed():
                retry_after = hour_window.retry_after()
                self._logger.warning(
                    "Rate limit exceeded (hour): %s on %s", client_id, path
                )
                return self._reject(
                    request,
                    LimitInfo(
                        retry_after, rph, max(0, rph - hour_window.current_count()),
                        3600, "hour", path,
                    ),
                )

        return await call_next(request)
