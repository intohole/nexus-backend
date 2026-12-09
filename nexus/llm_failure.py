"""LLM 失败分类单源：熔断记账/中性归还的判定面。

返回：
- "provider"：厂商/网关健康度失败 → 记熔断
- "cancelled"：任务取消
- "aborted"：中间件主动中止
- "local"：调用方本地语义（参数/配置/配额/预算/校验）→ 不记熔断，仅归还探测配额
"""
from __future__ import annotations

import asyncio
from typing import Literal

FailureClass = Literal["provider", "cancelled", "aborted", "local"]


def classify_llm_failure(exc: BaseException) -> FailureClass:
    from ironman.errors import ConfigError
    from ironman.middleware.pipeline import AbortedError

    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, AbortedError):
        return "aborted"
    if isinstance(exc, (ValueError, TypeError, KeyError, ConfigError)):
        return "local"
    try:
        from pydantic import ValidationError

        if isinstance(exc, ValidationError):
            return "local"
    except ImportError:  # pragma: no cover
        pass
    # 配额/预算拒绝=调用方本地语义，非 provider 健康度——旧形态兜底归 provider
    # 喂熔断，credits 耗尽后每笔必 raise→共享默认通道 5 连败即 OPEN（全舰队通道瘫）。
    # 402 直连形态不在本归一面：pm 网关 account 级 402 由网关 trip_breaker+改道，
    # 池耗尽回 502 gateway_exhausted；直连厂商欠费 ProviderError(402) 维持 provider
    # 档=快速失败 shedding（r155 陪审团裁决）。
    try:
        from ironman.errors import BudgetExceededError

        from nexus.credits import CreditsInsufficientError

        if isinstance(exc, (BudgetExceededError, CreditsInsufficientError)):
            return "local"
    except ImportError:  # pragma: no cover
        pass
    return "provider"
