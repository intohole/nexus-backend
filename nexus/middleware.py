"""中间件统一出口：日志/请求 ID/安全头/缓存/认证/启动页等聚合导出。"""
from nexus.middleware_core import (
    REQUEST_ID_HEADER,
    LoggingMiddleware,
    NotFoundCheckMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
    StaticAssetsCacheMiddleware,
    TokenCache,
    setup_cors,
)
from nexus.middleware_splash import LoadingSplashMiddleware
from nexus.middleware_auth import (
    DEFAULT_PUBLIC_API_PREFIXES,
    DEFAULT_WHITELIST_PATHS,
    ServiceAuthMiddleware,
)
from nexus.middleware_cache import CacheRule, ResponseCacheMiddleware
from nexus.middleware_exception import (
    ErrorHandlerMiddleware,
    setup_exception_handlers,
)

__all__ = [
    "setup_cors",
    "REQUEST_ID_HEADER",
    "RequestIdMiddleware",
    "LoggingMiddleware",
    "SecurityHeadersMiddleware",
    "NotFoundCheckMiddleware",
    "StaticAssetsCacheMiddleware",
    "TokenCache",
    "LoadingSplashMiddleware",
    "ErrorHandlerMiddleware",
    "ServiceAuthMiddleware",
    "ResponseCacheMiddleware",
    "CacheRule",
    "setup_exception_handlers",
    "DEFAULT_WHITELIST_PATHS",
    "DEFAULT_PUBLIC_API_PREFIXES",
]
