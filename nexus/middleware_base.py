"""改名兼容薄壳（r338）：middleware_base → middleware_core 正名。

旧导入路径逐名显式转发保兼容；退役触发器=adSmart/moutain/miniDeploy
三仓换核 nexus.middleware 公开门面部署确认后下轮退役。
"""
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

__all__ = [
    "REQUEST_ID_HEADER",
    "LoggingMiddleware",
    "NotFoundCheckMiddleware",
    "RequestIdMiddleware",
    "SecurityHeadersMiddleware",
    "StaticAssetsCacheMiddleware",
    "TokenCache",
    "setup_cors",
]
