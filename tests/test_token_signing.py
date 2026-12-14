from __future__ import annotations

import hashlib
import hmac
import time

from nexus.token_signing import mac_signature, sign_fields, token_expired, verify_fields


def _legacy_hmac(secret: str, payload: str, length: int = 32) -> str:
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:length]


def test_mac_signature_matches_legacy_construction():
    assert mac_signature("s3cret", "asset:1:2:1700000000", length=32) == _legacy_hmac("s3cret", "asset:1:2:1700000000")
    assert mac_signature(b"bytes", "x", length=16) == _legacy_hmac("bytes", "x", 16)


def test_sign_fields_byte_compat_four_repo_shapes():
    secret = "k"
    now = int(time.time())

    sig, exp = sign_fields("asset", 1, 2, secret=secret, ttl=7200, length=32)
    assert exp - now in (7200, 7201)
    assert sig == _legacy_hmac(secret, f"asset:1:2:{exp}")

    sig2, exp2 = sign_fields(7, secret=secret, ttl=600, length=32)
    assert sig2 == _legacy_hmac(secret, f"7:{exp2}")

    sig3, exp3 = sign_fields("app", "u1", "a/b.png", secret=secret, ttl=604800, sep="|", length=64)
    assert len(sig3) == 64
    assert sig3 == _legacy_hmac(secret, f"app|u1|a/b.png|{exp3}", 64)

    sig4, exp4 = sign_fields("attempt-share", 42, secret=secret, ttl=None, length=16)
    assert exp4 is None
    assert sig4 == _legacy_hmac(secret, "attempt-share:42", 16)


def test_verify_fields_roundtrip_and_rejects():
    sig, exp = sign_fields("asset", 1, 2, secret="k", ttl=7200)
    assert verify_fields("asset", 1, 2, sig=sig, exp=exp, secret="k", future_clamp=14400)
    assert not verify_fields("asset", 1, 3, sig=sig, exp=exp, secret="k")
    assert not verify_fields("asset", 1, 2, sig="", exp=exp, secret="k")
    assert not verify_fields("asset", 1, 2, sig=sig, exp=exp, secret="wrong")


def test_verify_fields_expiry_windows():
    sig, _ = sign_fields("x", secret="k", ttl=600)
    past = int(time.time()) - 10
    assert not verify_fields("x", sig=sig, exp=past, secret="k")

    far_future = int(time.time()) + 10_000
    far_sig = mac_signature("k", f"x:{far_future}")
    assert not verify_fields("x", sig=far_sig, exp=far_future, secret="k", future_clamp=1200)
    assert verify_fields("x", sig=far_sig, exp=far_future, secret="k")

    ever_sig = _legacy_hmac("k", "attempt-share:1", 16)
    assert verify_fields("attempt-share", 1, sig=ever_sig, exp=None, secret="k", length=16)


def test_token_expired_semantics():
    assert token_expired(None) is False
    assert token_expired(int(time.time()) - 1) is True
    assert token_expired(int(time.time()) + 100) is False
    assert token_expired(int(time.time()) + 100_000, future_clamp=600) is True


def test_wanxiang_query_string_packaging_keeps_bytes():
    sig, exp = sign_fields("wanxiang", "u9", "img/1.png", secret="s", ttl=3600, sep="|", length=64)
    expected = _legacy_hmac("s", f"wanxiang|u9|img/1.png|{exp}", 64)
    assert sig == expected
    assert verify_fields("wanxiang", "u9", "img/1.png", sig=sig, exp=exp, secret="s", sep="|", length=64, future_clamp=7200)
