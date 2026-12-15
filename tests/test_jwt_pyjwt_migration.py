"""PyJWT 换核守底（r345）：python-jose（PyPI 末版 2025-05 停维护 + CVE-2026-120459
零长度 HMAC secret 认证绕过）→ PyJWT 2.15.0 认证底座迁移。

互验资产：jose 铸 token × PyJWT 验签（跨库互验；jose 由 python-deps.json 全局
保证在位，UC/miniDeploy 尚未换核）。行为契约：verify_iat=False 对齐 jose 旧行为
（iat 未来不拒，exp 严格性不变宽）；空 secret 面 middleware_auth/auth_verify 双
guard 保持；JWKS RS256 链 PyJWK 构造等价。
"""
import time

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwt as jose_jwt

from nexus.aigc import KlingClient
from nexus.middleware_auth import UserTokenVerifier

KID = "kid-pyjwt-r345"
SECRET = "hs-secret-32-bytes-long-r345!!"


def _rsa_pair() -> tuple:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_jwk = pyjwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    pub_jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
    return private_key, pub_jwk


def _verifier_with_jwks(pub_jwk: dict) -> UserTokenVerifier:
    verifier = UserTokenVerifier(base_url="http://uc.internal", jwt_secret="")
    verifier._jwks = {KID: pub_jwk}
    verifier._jwks_fetched_at = time.time()
    return verifier


@pytest.mark.asyncio
async def test_hs256_jose_mint_pyjwt_verify() -> None:
    verifier = UserTokenVerifier(base_url="", jwt_secret=SECRET)
    token = jose_jwt.encode(
        {"sub": "42", "exp": int(time.time()) + 300}, SECRET, algorithm="HS256",
    )
    assert await verifier.verify(token) is True


@pytest.mark.asyncio
async def test_rs256_jose_mint_pyjwt_jwks_verify() -> None:
    private_key, pub_jwk = _rsa_pair()
    verifier = _verifier_with_jwks(pub_jwk)
    token = jose_jwt.encode(
        {"sub": "42", "exp": int(time.time()) + 600},
        private_key, algorithm="RS256", headers={"kid": KID},
    )
    assert await verifier.verify(token) is True


@pytest.mark.asyncio
async def test_service_rs256_sub_exposed() -> None:
    private_key, pub_jwk = _rsa_pair()
    verifier = _verifier_with_jwks(pub_jwk)
    token = jose_jwt.encode(
        {"sub": "app_demo", "role": "service", "exp": int(time.time()) + 600},
        private_key, algorithm="RS256", headers={"kid": KID},
    )
    assert await verifier.verify_service_sub(token) == "app_demo"


@pytest.mark.asyncio
async def test_future_iat_accepted_aligns_jose_legacy() -> None:
    verifier = UserTokenVerifier(base_url="", jwt_secret=SECRET)
    token = jose_jwt.encode(
        {"sub": "42", "exp": int(time.time()) + 300, "iat": int(time.time()) + 300},
        SECRET, algorithm="HS256",
    )
    assert await verifier.verify(token) is True


@pytest.mark.asyncio
async def test_expired_still_rejected() -> None:
    verifier = UserTokenVerifier(base_url="", jwt_secret=SECRET)
    token = jose_jwt.encode(
        {"sub": "42", "exp": int(time.time()) - 10}, SECRET, algorithm="HS256",
    )
    assert await verifier.verify(token) is False


@pytest.mark.asyncio
async def test_empty_secret_hs_branch_guarded() -> None:
    verifier = UserTokenVerifier(base_url="", jwt_secret="")
    token = jose_jwt.encode(
        {"sub": "42", "exp": int(time.time()) + 300}, "", algorithm="HS256",
    )
    assert await verifier.verify(token) is False


@pytest.mark.asyncio
async def test_malformed_token_rejected() -> None:
    verifier = UserTokenVerifier(base_url="", jwt_secret=SECRET)
    assert await verifier.verify("garbage") is False
    assert await verifier.verify("") is False


def test_pyjwt_rejects_empty_hmac_key_at_library_layer() -> None:
    token = jose_jwt.encode(
        {"sub": "attacker", "role": "admin", "exp": int(time.time()) + 300},
        "", algorithm="HS256",
    )
    with pytest.raises(pyjwt.exceptions.InvalidKeyError):
        pyjwt.decode(token, "", algorithms=["HS256"])


def test_kling_jwt_pyjwt_roundtrip() -> None:
    client = KlingClient(access_key="ak-demo", secret_key=SECRET)
    token = client._jwt_token()
    claims = pyjwt.decode(
        token, SECRET, algorithms=["HS256"],
        options={"verify_exp": False, "verify_nbf": False, "verify_iat": False},
    )
    assert claims["iss"] == "ak-demo"
    headers = pyjwt.get_unverified_header(token)
    assert headers["alg"] == "HS256"
