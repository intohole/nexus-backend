"""type 闸下沉测试（黑名单式）：refresh/mfa_challenge 令牌不得过用户令牌验证。

同窗三处（uc_sdk JWKS/HS256 路径 + middleware_auth.UserTokenVerifier.verify()）
与 UC jwt.verify_token 同形态；无 type claim 的自铸 token（r167 e2e 通道）不受影响。
"""
from __future__ import annotations

import time

import pytest
from jose import jwt as jose_jwt

from nexus.middleware_auth import UserTokenVerifier

SECRET = "test-type-gate-secret"


def _mint(token_type: str | None, **extra) -> str:
    claims: dict = {"sub": "42", "exp": int(time.time()) + 300}
    if token_type is not None:
        claims["type"] = token_type
    claims.update(extra)
    return jose_jwt.encode(claims, SECRET, algorithm="HS256")


@pytest.fixture
def verifier() -> UserTokenVerifier:
    return UserTokenVerifier(base_url="", jwt_secret=SECRET)


@pytest.mark.asyncio
async def test_verify_rejects_refresh_token(verifier: UserTokenVerifier) -> None:
    assert await verifier.verify(_mint("refresh")) is False


@pytest.mark.asyncio
async def test_verify_rejects_mfa_challenge_token(verifier: UserTokenVerifier) -> None:
    assert await verifier.verify(_mint("mfa_challenge")) is False


@pytest.mark.asyncio
async def test_verify_accepts_access_token(verifier: UserTokenVerifier) -> None:
    assert await verifier.verify(_mint("access")) is True


@pytest.mark.asyncio
async def test_verify_accepts_legacy_token_without_type_claim(verifier: UserTokenVerifier) -> None:
    # r167 判例 e2e 自铸通道：无 type claim 不拒（黑名单式核心约束）
    assert await verifier.verify(_mint(None)) is True


@pytest.mark.asyncio
async def test_sdk_local_path_rejects_refresh_token() -> None:
    from nexus.uc_sdk import UserCenterSDK

    client = UserCenterSDK.__new__(UserCenterSDK)
    client.jwt_secret_key = SECRET
    client.app_key = "test-app"
    client._blacklist_cache = _StubBlacklist()
    token = _mint("refresh")
    result = await UserCenterSDK._verify_token_local(client, token, None)
    assert result["success"] is False
    assert "not allowed" in result["detail"]


@pytest.mark.asyncio
async def test_sdk_local_path_accepts_access_token() -> None:
    from nexus.uc_sdk import UserCenterSDK

    client = UserCenterSDK.__new__(UserCenterSDK)
    client.jwt_secret_key = SECRET
    client.app_key = "test-app"
    client._blacklist_cache = _StubBlacklist()
    token = _mint("access", display_name="tester")
    result = await UserCenterSDK._verify_token_local(client, token, None)
    assert result["success"] is True
    assert result["user_id"] == "42"


class _StubBlacklist:
    async def is_blacklisted(self, jti: str) -> bool:
        return False

    def needs_sync(self) -> bool:
        return False
