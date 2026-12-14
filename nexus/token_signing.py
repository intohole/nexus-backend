"""时效签名 token 原语（租约语义）：HMAC-SHA256 截断 + 过期窗 + 常时比较。

与 signed_page（产权语义：同 slug 恒同 sig、档案永续）相对：本模块面向
内嵌过期、到期即失效的短命 token（分享口令/资源直链/播放口令族）。

r340 收归四仓分叉面（piying/arcade/wanxiang/shensi）：分隔符 `:`/`|`、
截断 16/32/全长、TTL 600s/2h/7d/永续、未来窗 clamp（旧仅 piying 有，
其余三仓缺失=安全缺口，收归后经 future_clamp 补齐）。

payload 字节兼容律：fields 逐个 str() 后按 sep 连接，exp 非空时以
`sep + str(exp)` 追加——与四仓旧手搓逐字节同构（存量外发 token 不失效）。
fields 不得含 sep 字符（与旧实现同假设，收归不引入新约束）。
"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Optional, Union

__all__ = [
    "mac_signature",
    "sign_fields",
    "verify_fields",
    "token_expired",
]

Secret = Union[str, bytes]


def _secret_bytes(secret: Secret) -> bytes:
    return secret.encode("utf-8") if isinstance(secret, str) else secret


def _now() -> int:
    return int(time.time())


def mac_signature(secret: Secret, payload: str, length: int = 32) -> str:
    """HMAC-SHA256(secret, payload) hexdigest 截断 length 位。"""
    return hmac.new(_secret_bytes(secret), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:length]


def sign_fields(
    *fields: object,
    secret: Secret,
    ttl: Optional[int] = None,
    sep: str = ":",
    length: int = 32,
) -> tuple[str, Optional[int]]:
    """对 fields 生成签名，返回 (sig, exp)；ttl=None 为永续变体返回 (sig, None)。"""
    if ttl is None:
        payload = sep.join(str(field) for field in fields)
        return mac_signature(secret, payload, length), None
    exp = _now() + ttl
    payload = sep.join(str(field) for field in fields) + sep + str(exp)
    return mac_signature(secret, payload, length), exp


def token_expired(exp: Optional[int], *, future_clamp: Optional[int] = None) -> bool:
    """过期判定：None=永续不过期；exp 早于当前=过期；future_clamp 非空且
    exp 超出 now+clamp=不可能 token（签名方从未可能签出的未来戳）拒收。"""
    if exp is None:
        return False
    now = _now()
    if exp < now:
        return True
    return future_clamp is not None and exp > now + future_clamp


def verify_fields(
    *fields: object,
    sig: str,
    exp: Optional[int],
    secret: Secret,
    sep: str = ":",
    length: int = 32,
    future_clamp: Optional[int] = None,
) -> bool:
    """校验签名：过期/不可能未来戳拒收（fail-closed），余下常时比较。"""
    if not sig or token_expired(exp, future_clamp=future_clamp):
        return False
    payload = sep.join(str(field) for field in fields)
    if exp is not None:
        payload += sep + str(exp)
    return hmac.compare_digest(mac_signature(secret, payload, length), str(sig))
