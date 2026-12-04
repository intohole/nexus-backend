"""check-permission 降级缓存契约（r289 遗留#1/R5 直兑）。

三态失败分类：UC 正常应答=确定性判定（正/负均写缓存）；UC success=False
（token 失效类）=确定性负判定写缓存；仅 SDK 异常（网络/超时/5xx）=非确定性，
禁写缓存且仅回退 stale 正值。根治缺陷：异常路径把 False 写进缓存固化 30s
（权限为 True 的用户在 UC 瞬断窗被误拒——permissions.py:63-65 False 冻结）。
撤权窗声明（R4）：正常窗=PERM_CACHE_TTL；UC 故障窗内正值 stale 回退窗=
PERM_CACHE_STALE_TTL，撤权延迟上限即后者。
"""
from __future__ import annotations

import time
from typing import Optional

import pytest
from fastapi.security import HTTPAuthorizationCredentials

import nexus.permissions as perms


def _creds(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


class _FakeSdk:
    def __init__(self, holder: dict[str, object], calls: list[str]) -> None:
        self._holder = holder
        self._calls = calls

    async def check_permission(self, token: str, permission: str) -> dict[str, object]:
        self._calls.append(permission)
        outcome = self._holder["outcome"]
        if isinstance(outcome, Exception):
            raise outcome
        result: dict[str, object] = dict(outcome)  # type: ignore[arg-type]
        return result


class _FakeAuthDeps:
    def __init__(self, sdk: _FakeSdk, role: str = "user") -> None:
        self._sdk = sdk
        self._role = role

    async def validate_token(self, token: str) -> Optional[dict[str, object]]:
        return {"user_id": "2", "username": "lxz", "role": self._role}

    async def get_sdk(self) -> _FakeSdk:
        return self._sdk


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    outcome: object,
    role: str = "user",
) -> tuple[list[str], dict[str, object]]:
    monkeypatch.setattr(perms, "PERM_CACHE_TTL", 0.05)
    monkeypatch.setattr(perms, "PERM_CACHE_STALE_TTL", 10)
    monkeypatch.setattr(perms, "_permission_deps", None)
    calls: list[str] = []
    holder: dict[str, object] = {"outcome": outcome}
    sdk = _FakeSdk(holder, calls)
    monkeypatch.setattr(perms, "get_auth_deps", lambda: _FakeAuthDeps(sdk, role))
    return calls, holder


def _fresh_deps(monkeypatch: pytest.MonkeyPatch) -> perms.PermissionDependencies:
    monkeypatch.setattr(perms, "PERM_CACHE_TTL", 0.05)
    monkeypatch.setattr(perms, "PERM_CACHE_STALE_TTL", 10)
    monkeypatch.setattr(perms, "_permission_deps", None)
    return perms.get_permission_deps()


@pytest.mark.asyncio
async def test_success_positive_writes_cache_and_hits(monkeypatch):
    calls, _ = _patch(monkeypatch, {"success": True, "data": {"has_permission": True}})
    deps = perms.get_permission_deps()
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is True
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is True
    assert calls == ["admin.access"]


@pytest.mark.asyncio
async def test_deterministic_negative_cached(monkeypatch):
    calls, _ = _patch(monkeypatch, {"success": True, "data": {"has_permission": False}})
    deps = perms.get_permission_deps()
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_uc_invalid_token_negative_cached(monkeypatch):
    calls, _ = _patch(monkeypatch, {"success": False, "message": "Invalid token"})
    deps = perms.get_permission_deps()
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_sdk_exception_not_cached_fail_closed(monkeypatch):
    calls, _ = _patch(monkeypatch, RuntimeError("uc down"))
    deps = perms.get_permission_deps()
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert len(calls) == 2
    key = f"{await perms._hash_token('tk')}:admin.access"
    assert deps._perm_cache.get(key) is None


@pytest.mark.asyncio
async def test_sdk_exception_stale_positive_fallback(monkeypatch):
    calls, holder = _patch(monkeypatch, {"success": True, "data": {"has_permission": True}})
    deps = perms.get_permission_deps()
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is True
    time.sleep(0.08)
    holder["outcome"] = RuntimeError("uc down")
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is True
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_sdk_exception_negative_stale_not_used_and_not_cached(monkeypatch):
    calls, holder = _patch(monkeypatch, {"success": True, "data": {"has_permission": False}})
    deps = perms.get_permission_deps()
    key = f"{await perms._hash_token('tk')}:admin.access"
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    time.sleep(0.08)
    holder["outcome"] = RuntimeError("uc down")
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert len(calls) == 2
    assert deps._perm_cache.get(key) is None


@pytest.mark.asyncio
async def test_service_role_short_circuit(monkeypatch):
    calls, _ = _patch(
        monkeypatch, {"success": True, "data": {"has_permission": False}}, role="service"
    )
    deps = perms.get_permission_deps()
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is True
    assert calls == []


@pytest.mark.asyncio
async def test_missing_sdk_fail_closed(monkeypatch):
    _fresh_deps(monkeypatch)
    calls: list[str] = []

    class _NoneSdkAuthDeps:
        async def validate_token(self, token: str) -> Optional[dict[str, object]]:
            return {"user_id": "2", "role": "user"}

        async def get_sdk(self) -> None:
            return None

    monkeypatch.setattr(perms, "get_auth_deps", lambda: _NoneSdkAuthDeps())
    deps = perms.get_permission_deps()
    assert await deps.user_has_permission(_creds("tk"), "admin.access") is False
    assert calls == []
