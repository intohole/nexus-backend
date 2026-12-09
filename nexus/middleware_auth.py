"""认证中间件：用户令牌校验与服务间鉴权，含公开路径白名单。"""
from __future__ import annotations

import hmac
import os
import time
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

import httpx
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from nexus.logging import get_logger
from nexus.middleware_base import TokenCache
from nexus.utils.net import get_client_ip

DEFAULT_WHITELIST_PATHS: Tuple[str, ...] = (
    "/health", "/api/health", "/",
)

DEFAULT_PUBLIC_API_PREFIXES: Tuple[str, ...] = (
    "/api/auth/login", "/api/auth/register", "/api/auth/refresh",
    "/api/auth/config", "/api/auth/login-page-config", "/api/auth/uc/config",
    "/api/vip/levels", "/api/invite-codes/validate",
    "/.well-known",
    "/api/gateway/healthz",
)

DEFAULT_STATIC_EXTENSIONS: Tuple[str, ...] = (
    ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
    ".woff", ".woff2", ".ttf", ".eot", ".map", ".html",
)

DEFAULT_STATIC_ROUTE_PREFIXES: Tuple[str, ...] = (
    "/assets", "/static", "/statics",
)

_JWKS_TTL_SECONDS: int = 300
_JWKS_TIMEOUT_SECONDS: float = 5.0
_JWKS_FORCED_REFRESH_MIN_INTERVAL_S: float = 60.0
_USER_TOKEN_CACHE_TTL: int = 60
_USER_TOKEN_CACHE_MAXSIZE: int = 2000


class UserTokenVerifier:
    """JWT 验签：RS256(UC JWKS) 优先，HS256(UC__JWT_SECRET) 兜底，验签通过结果短期缓存。

    - verify: 用户 JWT 验签（allow_user_tokens 场景）；
    - verify_service: 服务 JWT 验签（role=service 或 sub=app_*），供服务间认证使用。

    信任边界（S202 IA3 判留声明）：HS256 兜底承载舰队 e2e 自铸 token 通道（r167 判例）
    ，持有 UC__JWT_SECRET 即可伪造两种 token——收窄触发器=IA8 secret-scanning 窗/
    e2e RS256 迁移专项/首次泄露事故，勿在本文件单独收窄。
    """

    def __init__(self, base_url: str = "", jwt_secret: str = "") -> None:
        self._base_url: str = (base_url or "").rstrip("/")
        self._jwt_secret: str = jwt_secret or ""
        self._jwks: Dict[str, Dict[str, object]] = {}
        self._jwks_fetched_at: float = 0.0
        self._cache: TokenCache = TokenCache(maxsize=_USER_TOKEN_CACHE_MAXSIZE, ttl=_USER_TOKEN_CACHE_TTL)
        self._service_cache: TokenCache = TokenCache(maxsize=_USER_TOKEN_CACHE_MAXSIZE, ttl=_USER_TOKEN_CACHE_TTL)
        self._logger = get_logger("nexus.user_token")

    @property
    def configured(self) -> bool:
        return bool(self._base_url or self._jwt_secret)

    async def verify(self, token: str) -> bool:
        if not token:
            return False
        if self._cache.get(token) is not None:
            return True
        payload: Optional[Dict[str, object]] = await self._decode(token)
        if payload is None:
            return False
        # type 闸下沉（黑名单式，与 uc_sdk/auth_verify 同窗同形态 2026-12）：
        # refresh/mfa_challenge 令牌不得过用户令牌门；无 type claim 的自铸
        # token（r167 判例 e2e 通道）不受影响。
        if payload.get("type") in ("refresh", "mfa_challenge"):
            return False
        self._cache.set(token, True)
        return True

    async def verify_service(self, token: str) -> bool:
        """验签服务 JWT：仅放行 UC 签发的 role=service / sub=app_* 令牌。"""
        return await self.verify_service_sub(token) is not None

    async def verify_service_sub(self, token: str) -> Optional[str]:
        """验签服务 JWT 并返回 sub（r249 R1 身份透出源）；失败/非服务令牌返回 None。"""
        if not token:
            return None
        cached: object = self._service_cache.get(token)
        if cached is not None:
            return str(cached)
        payload: Optional[Dict[str, object]] = await self._decode(token)
        if payload is None:
            return None
        sub: str = str(payload.get("sub") or "")
        role: str = str(payload.get("role") or "")
        if role != "service" and not sub.startswith("app_"):
            return None
        self._service_cache.set(token, sub)
        return sub

    async def _decode(self, token: str) -> Optional[Dict[str, object]]:
        try:
            from jose import jwt as jose_jwt
        except ImportError:
            self._logger.warning("python-jose 未安装，无法校验用户令牌")
            return None
        try:
            header: Dict[str, object] = jose_jwt.get_unverified_header(token)
        except Exception:
            return None
        algorithm: str = str(header.get("alg", ""))
        if algorithm == "RS256":
            kid: object = header.get("kid")
            key: object = await self._rsa_key(kid)
            if key is None:
                return None
            payload: Optional[Dict[str, object]] = self._decode_payload(jose_jwt, token, key, ["RS256"])
            if payload is None:
                payload = await self._retry_with_refreshed_key(jose_jwt, token, kid)
            return payload
        if algorithm == "HS256" and self._jwt_secret:
            return self._decode_payload(jose_jwt, token, self._jwt_secret, ["HS256"])
        return None

    async def _retry_with_refreshed_key(
        self, jose_jwt: object, token: str, kid: object,
    ) -> Optional[Dict[str, object]]:
        # same-kid 换钥（UC 侧键值变更）签名失败即限频刷钥一次重试；垃圾签名洪流
        # 逐请求打 UC JWKS=放大 DoS，与 uc_sdk/auth_verify 同用 60s 限频单时钟纪律
        if time.time() - self._jwks_fetched_at <= _JWKS_FORCED_REFRESH_MIN_INTERVAL_S:
            return None
        await self._refresh_jwks()
        jwk_data: Optional[Dict[str, object]] = self._jwks.get(kid)
        if jwk_data is None:
            return None
        try:
            from jose import jwk as jose_jwk
            refreshed_key: object = jose_jwk.construct(jwk_data)
        except Exception:
            return None
        return self._decode_payload(jose_jwt, token, refreshed_key, ["RS256"])

    @staticmethod
    def _decode_payload(
        jose_jwt: object, token: str, key: object, algorithms: List[str],
    ) -> Optional[Dict[str, object]]:
        try:
            payload: Dict[str, object] = jose_jwt.decode(token, key, algorithms=algorithms)
        except Exception:
            return None
        if not payload.get("sub"):
            return None
        return payload

    async def _rsa_key(self, kid: object) -> Optional[object]:
        if not self._base_url:
            return None
        if kid not in self._jwks and time.time() - self._jwks_fetched_at > _JWKS_TTL_SECONDS:
            await self._refresh_jwks()
        jwk_data: Optional[Dict[str, object]] = self._jwks.get(kid)
        if jwk_data is None:
            # 未知 kid 的强制刷新限频：垃圾 kid 洪流逐请求打 UC JWKS=放大 DoS；
            # 60s 内只刷一次，合法轮换的传播延迟上界同步为 60s（TTL 刷新仍在）。
            if time.time() - self._jwks_fetched_at > _JWKS_FORCED_REFRESH_MIN_INTERVAL_S:
                await self._refresh_jwks()
                jwk_data = self._jwks.get(kid)
        if jwk_data is None:
            return None
        try:
            from jose import jwk as jose_jwk
            return jose_jwk.construct(jwk_data)
        except Exception:
            return None

    async def _refresh_jwks(self) -> None:
        self._jwks_fetched_at = time.time()
        try:
            async with httpx.AsyncClient(timeout=_JWKS_TIMEOUT_SECONDS) as client:
                response = await client.get(f"{self._base_url}/.well-known/jwks.json")
            if response.status_code != 200:
                self._logger.warning("UC JWKS 拉取失败: status=%s", response.status_code)
                return
            keys: List[Dict[str, object]] = response.json().get("keys", [])
            self._jwks = {str(k.get("kid")): k for k in keys if k.get("kid")}
            self._logger.info("UC JWKS 已加载: keys=%s", len(self._jwks))
        except Exception as exc:
            self._logger.warning("UC JWKS 拉取异常: %s", exc)


def build_default_verifier() -> UserTokenVerifier:
    base_url: str = os.environ.get("UC__BASE_URL", "") or os.environ.get("UC_BASE_URL", "")
    jwt_secret: str = os.environ.get("UC__JWT_SECRET", "") or os.environ.get("UC_JWT_SECRET", "")
    return UserTokenVerifier(base_url=base_url, jwt_secret=jwt_secret)


class ServiceAuthMiddleware(BaseHTTPMiddleware):
    """内部服务认证网关。

    - 服务间调用：X-Service-Token / Bearer 必须是 UC 签发的服务 JWT（role=service / sub=app_*）验签通过，
      静态 SERVICE_TOKEN 比对仅作过渡期兜底；
    - 终端用户调用（allow_user_tokens=True）：仅放行 UC 真实验签通过的用户 JWT，其余一律 401；
    - 文档路径（/docs /redoc /openapi.json）不属于默认放行范围。
    """

    def __init__(
        self,
        app,
        whitelist_paths: Optional[List[str]] = None,
        public_api_prefixes: Optional[List[str]] = None,
        static_extensions: Optional[List[str]] = None,
        static_route_prefixes: Optional[List[str]] = None,
        allow_user_tokens: bool = False,
        service_token: Optional[str] = None,
        token_verifier: Optional[UserTokenVerifier] = None,
    ) -> None:
        super().__init__(app)
        self._whitelist: Tuple[str, ...] = tuple(whitelist_paths) if whitelist_paths else DEFAULT_WHITELIST_PATHS
        self._public_prefixes: Tuple[str, ...] = tuple(public_api_prefixes) if public_api_prefixes else DEFAULT_PUBLIC_API_PREFIXES
        self._static_exts: Tuple[str, ...] = tuple(static_extensions) if static_extensions else DEFAULT_STATIC_EXTENSIONS
        self._static_routes: Tuple[str, ...] = tuple(static_route_prefixes) if static_route_prefixes else DEFAULT_STATIC_ROUTE_PREFIXES
        self._allow_user_tokens: bool = allow_user_tokens
        self._prefix: str = os.environ.get("PATH_PREFIX", "")
        self._service_token: Optional[str] = service_token
        self._verifier: UserTokenVerifier = token_verifier or build_default_verifier()
        self._logger = get_logger("nexus.service_auth")
        if self._allow_user_tokens and not self._verifier.configured:
            self._logger.warning(
                "allow_user_tokens=True 但未配置 UC__BASE_URL/UC__JWT_SECRET，用户令牌将全部拒绝",
            )

    def _get_service_token(self) -> str:
        if self._service_token is not None:
            return self._service_token
        return os.environ.get("SERVICE_TOKEN", "")

    def _strip_prefix(self, path: str) -> str:
        if self._prefix and path.startswith(self._prefix):
            return path[len(self._prefix):]
        return path

    def _is_static_route(self, path: str) -> bool:
        return any(path == p or path.startswith(p + "/") for p in self._static_routes)

    def _is_public(self, path: str) -> bool:
        if path in self._whitelist or any(path.startswith(p + "/") for p in self._whitelist):
            return True
        if any(path == p or path.startswith(p + "/") for p in self._public_prefixes):
            return True
        if any(path.endswith(ext) for ext in self._static_exts) and self._is_static_route(path):
            return True
        return False

    @staticmethod
    def _bearer_token(request: Request) -> str:
        from nexus.auth import extract_bearer_token

        return extract_bearer_token(request.headers.get("Authorization")) or ""

    def _extract_token(self, request: Request) -> str:
        header_token: str = request.headers.get("X-Service-Token", "")
        if header_token:
            return header_token
        # cookie 源退役：可被同域子域 cookie tossing 注入，服务凭证只走 header
        return self._bearer_token(request)

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path: str = self._strip_prefix(request.url.path)
        if self._is_public(path):
            return await call_next(request)

        token: str = self._extract_token(request)
        service_token: str = self._get_service_token()

        # UC 验签主通道不受静态 SERVICE_TOKEN 配置门控：空守卫原挡在验签前，
        # 按目标架构只配 UC 凭证（无 SERVICE_TOKEN）的服务会被整仓 403。
        # r249 R1：verify_service_sub 透出 sub 到 request.state.service_sub；
        # 自定义 verifier 无此方法时回退旧 bool 通道（兼容嵌入方鸭子类型）。
        if token:
            verify_sub = getattr(self._verifier, "verify_service_sub", None)
            if verify_sub is not None:
                service_sub: str = await verify_sub(token) or ""
                if service_sub:
                    request.state.service_sub = service_sub
                    return await call_next(request)
            elif await self._verifier.verify_service(token):
                return await call_next(request)

        if token and service_token and token.isascii() and hmac.compare_digest(token, service_token):
            return await call_next(request)

        bearer: str = self._bearer_token(request)
        if self._allow_user_tokens and bearer and await self._verifier.verify(bearer):
            return await call_next(request)

        if not service_token and not self._verifier.configured:
            client_ip: str = get_client_ip(request)
            self._logger.warning(
                "SERVICE_TOKEN not set, denying non-public request: path=%s method=%s ip=%s",
                path, request.method, client_ip,
            )
            return JSONResponse(
                status_code=403,
                content={"detail": "Service auth not configured"},
            )

        client_ip = get_client_ip(request)
        self._logger.warning(
            "Service auth denied: path=%s method=%s ip=%s reason=%s",
            path, request.method, client_ip,
            "invalid_user_token" if bearer else "missing_credential",
        )
        return JSONResponse(status_code=401, content={"detail": "Invalid service token"})

__all__ = ["DEFAULT_PUBLIC_API_PREFIXES"]
