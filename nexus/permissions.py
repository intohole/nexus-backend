"""权限依赖：用户令牌与 API Key 两类鉴权依赖装配，含鉴权组合器。

依赖方向：本模块（鉴权 authz）→ nexus.auth（认证 authn），单向向下；
require_permission/require_api_key 等"认证+鉴权"组合器收拢在此，
auth.py 保持纯认证层，不反向 import 本模块。
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from nexus.auth import extract_bearer_token, get_auth_deps
from nexus.logging import get_logger
from nexus.utils.cache import SyncTTLCache

logger = get_logger("nexus.permissions")

_security: HTTPBearer = HTTPBearer(auto_error=False)


async def _hash_token(token: str) -> str:
    import hashlib
    return hashlib.sha256(token.encode()).hexdigest()


PERM_CACHE_TTL: int = 30
PERM_CACHE_STALE_TTL: int = 300
PERM_CACHE_MAXSIZE: int = 10000


class PermissionDependencies:
    """UC check-permission 降级缓存（r289 R5/r292 修正型）。

    失败三态分类：UC 正常应答（success=True）=确定性判定，正/负均写缓存；
    UC success=False（token 失效类）=确定性负判定写缓存；仅 SDK 异常（网络/
    超时/5xx）=非确定性——禁写缓存（根治 False 冻结：权限为 True 的用户在
    UC 瞬断窗被误拒 30s），且仅回退 stale 正值（负值不 stale，防暂态失败窗
    固化拒绝）。

    撤权窗声明（r289 R4）：正常窗=PERM_CACHE_TTL（30s）；UC 故障窗内正值
    stale 回退窗=PERM_CACHE_STALE_TTL（300s），撤权生效延迟上限即后者。
    """

    def __init__(self) -> None:
        self._perm_cache: SyncTTLCache[bool] = SyncTTLCache(
            default_ttl=PERM_CACHE_TTL,
            max_size=PERM_CACHE_MAXSIZE,
            stale_ttl=PERM_CACHE_STALE_TTL,
        )

    async def user_has_permission(
        self,
        credentials: object,
        permission_code: str,
    ) -> bool:
        if credentials is None:
            return False
        result = await get_auth_deps().validate_token(
            credentials.credentials
        )
        if not result:
            return False
        if result.get("role") == "service":
            return True
        cache_key = f"{await _hash_token(credentials.credentials)}:{permission_code}"
        cached = self._perm_cache.get(cache_key)
        if cached is not None:
            return cached
        sdk = await get_auth_deps().get_sdk()
        if sdk is None:
            return False
        try:
            perm_result = await sdk.check_permission(
                credentials.credentials, permission_code
            )
        except Exception as exc:
            logger.warning("Permission check failed: %s", str(exc))
            stale = self._perm_cache.stale_get(cache_key)
            if stale is True:
                logger.warning(
                    "Permission stale fallback (UC degraded): code=%s", permission_code
                )
                return True
            return False
        if perm_result.get("success"):
            has = bool(perm_result.get("data", {}).get("has_permission", False))
            self._perm_cache[cache_key] = has
            return has
        self._perm_cache[cache_key] = False
        return False

    async def get_user_org_id(self, credentials: object) -> Optional[str]:
        if credentials is None:
            return None
        result = await get_auth_deps().validate_token(
            credentials.credentials
        )
        if not result:
            return None
        org_id_raw = result.get("org_id")
        return str(org_id_raw) if org_id_raw is not None else None


_permission_deps: Optional[PermissionDependencies] = None


def get_permission_deps() -> PermissionDependencies:
    global _permission_deps
    if _permission_deps is None:
        _permission_deps = PermissionDependencies()
    return _permission_deps


API_KEY_CACHE_TTL: int = 30
API_KEY_CACHE_MAXSIZE: int = 5000


class ApiKeyDependencies:
    def __init__(self) -> None:
        self._cache: SyncTTLCache = SyncTTLCache(default_ttl=API_KEY_CACHE_TTL, max_size=API_KEY_CACHE_MAXSIZE)

    async def verify(self, api_key: str, scope: Optional[str] = None) -> Optional[dict[str, object]]:
        cache_key = f"{await _hash_token(api_key)}:{scope or '*'}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached if cached else None
        sdk = await get_auth_deps().get_sdk()
        if sdk is None:
            return None
        from nexus.service_client import get_service_token

        service_token = await get_service_token()
        if not service_token:
            logger.warning("API key verify skipped: service token 未配置")
            return None
        try:
            # UC internal 端点鉴权只读 X-Service-Token（不放 Authorization，
            # SDK 的用户/服务 Bearer 不会被 _require_service_token 接受）
            result = await sdk._request(
                "POST", "/api/internal/api-key/verify",
                headers={"X-Service-Token": service_token},
                json={"api_key": api_key, "scope": scope},
            )
        except Exception as exc:
            logger.warning("API key verify failed: %s", str(exc))
            return None
        data = result.get("data", {}) if result.get("success") else {}
        if not data.get("valid"):
            # 负缓存存 False 哨兵：存 None 会让 TTLCache.get 恒返 None、
            # 「命中」判定永不成立，垃圾 key 每次都出站打 UC。
            self._cache[cache_key] = False
            return None
        self._cache[cache_key] = data
        return data


_api_key_deps: Optional[ApiKeyDependencies] = None


def get_api_key_deps() -> ApiKeyDependencies:
    global _api_key_deps
    if _api_key_deps is None:
        _api_key_deps = ApiKeyDependencies()
    return _api_key_deps


def require_permission(permission_code: str) -> Callable:
    """返回 FastAPI 依赖，校验当前用户是否具备指定权限码。

    用法: async def ep(user = Depends(require_permission("adsmart.campaign.manage"))): ...
    """
    async def dependency(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(_security),
    ) -> dict[str, object]:
        if credentials is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        user: dict[str, object] = await get_auth_deps().get_user_full(credentials)
        has: bool = await get_permission_deps().user_has_permission(
            credentials, permission_code
        )
        if not has:
            raise HTTPException(status_code=403, detail="无权限执行该操作")
        return user
    return dependency


async def get_current_org_id_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_security),
) -> Optional[str]:
    return await get_permission_deps().get_user_org_id(credentials)


def require_api_key(scope: Optional[str] = None) -> Callable:
    """返回 FastAPI 依赖，校验开放 API Key（Authorization: Bearer / X-Api-Key）。

    用法: async def ep(info = Depends(require_api_key("adsmart.campaign.read"))): ...
    """
    async def dependency(
        authorization: Optional[str] = None,
        x_api_key: Optional[str] = None,
    ) -> dict[str, object]:
        api_key: str = x_api_key or extract_bearer_token(authorization or "")
        if not api_key:
            raise HTTPException(status_code=401, detail="缺少 API Key")
        info: Optional[dict[str, object]] = await get_api_key_deps().verify(api_key, scope)
        if not info:
            raise HTTPException(status_code=401, detail="API Key 无效或不具备所需权限")
        return info
    return dependency


ADMIN_PERMISSION_CODE = "admin.access"


async def _validate_admin_token(
    authorization: Optional[str], detail: str,
) -> dict[str, object]:
    token = extract_bearer_token(authorization or "")
    if not token:
        raise HTTPException(status_code=401, detail="未授权或登录已过期")
    result: Optional[dict[str, object]] = await get_auth_deps().validate_token(token)
    if not result or not result.get("user_id"):
        raise HTTPException(status_code=401, detail="未授权或登录已过期")
    if result.get("role") == "service":
        return result
    from fastapi.security.http import HTTPAuthorizationCredentials as _Creds

    has = await get_permission_deps().user_has_permission(
        _Creds(scheme="Bearer", credentials=token), ADMIN_PERMISSION_CODE
    )
    if not has:
        raise HTTPException(status_code=403, detail=detail)
    return result


def require_admin(*, detail: str = "需要管理员权限") -> Callable:
    """返回 FastAPI 依赖，校验平台管理员权限点后返回原始 UC 用户 dict。

    判定走显式权限点（UC check-permission，30s 缓存），不读 JWT role claim
    ——成员档位与平台权限语义分列后 role claim 恒 "user"（r226）。

    用法: async def ep(user = Depends(require_admin())): ...
    """
    async def dependency(
        authorization: Optional[str] = Header(None),
    ) -> dict[str, object]:
        return await _validate_admin_token(authorization, detail)
    return dependency


def require_admin_id(*, detail: str = "需要管理员权限") -> Callable:
    """返回 FastAPI 依赖，校验平台管理员权限点后返回 user_id 字符串。

    用法: async def ep(admin_id = Depends(require_admin_id())): ...
    """
    async def dependency(
        authorization: Optional[str] = Header(None),
    ) -> str:
        result = await _validate_admin_token(authorization, detail)
        return str(result.get("user_id") or "")
    return dependency


__all__ = [
    "PermissionDependencies",
    "get_permission_deps",
    "ApiKeyDependencies",
    "get_api_key_deps",
    "require_permission",
    "get_current_org_id_optional",
    "require_api_key",
    "require_admin",
    "require_admin_id",
]
