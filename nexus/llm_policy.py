"""LLM 调用策略组合原语（r311）：把 nexus 既有守卫散件按业务声明编排成一段骨架。

litellm Router 覆盖对表（R2 落档 middleware rounds/r311.md）：retries=with_llm_retry、
cooldowns=circuit_breaker、budgets=CostGuard/llm_budget、rate limits=LLMRateLimiter、
fallbacks=ask/extract fallback 形参——本原语不重造任何守卫语义，只做调用前的
组合编排：fake 短路→门禁（init+fail-closed 可用性）→限流→预算→异常兜底钩子。
业务侧用法见 tutorCrew/geniusStudent 试点（仓内 llm_guard 薄壳换核，调用点零改动）。
"""
from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import AsyncGenerator, Awaitable, Callable, Optional

from nexus.cost_guard import get_cost_guard
from nexus.llm_rate_limiter import get_llm_rate_limiter
from nexus.logging import get_logger

logger = get_logger("nexus.llm_policy")

__all__ = ["LLMCallPolicy", "llm_guard", "guarded_stream"]


def _plain(obj):
    return obj() if callable(obj) else obj


@dataclass(frozen=True)
class LLMCallPolicy:
    caller: str = ""
    background: bool = False
    require_configured: bool = False
    estimated_tokens: int = 2000
    operation: str = ""
    init: Optional[Callable[[], Awaitable[bool]]] = None
    is_configured: Optional[Callable[[], bool]] = None
    fake_enabled: Optional[Callable[[], bool]] = None
    fake_llm: Optional[Callable[..., object]] = None
    error_classifier: Optional[Callable[[Exception], str]] = None
    error_hook: Optional[Callable[[object, str], object]] = None
    cost_guard: Optional[Callable[[], object]] = None


def llm_guard(
    policy: LLMCallPolicy,
    fallback,
    *,
    require_configured: Optional[bool] = None,
    background: Optional[bool] = None,
) -> Callable:
    """策略化 LLM 调用护栏：fallback 传工厂保证可变默认值每次新鲜。

    per-call 的 require_configured/background 传 None 时取 policy 声明值，
    显式传入覆盖——同一仓不同函数不同档位的场景不用拆多个 policy 实例。
    门禁契约（P2-3 钉死）：init 恒先跑、is_configured 为 init 后复检（fail-closed
    语义=init 失败或复检不过一律 fallback，与 configure_ironman 的 fail-open 相反）；
    require_configured=True 而漏配 is_configured 钩子时构造期 fail-fast 不静默放行。
    """
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            name = policy.caller or fn.__name__
            fb = _plain(fallback)
            if policy.fake_enabled is not None and policy.fake_llm is not None and policy.fake_enabled():
                return policy.fake_llm(fn.__name__, args, kwargs, fallback)
            if policy.init is not None and not await policy.init():
                return fb
            need_configured = policy.require_configured if require_configured is None else require_configured
            if need_configured:
                if policy.is_configured is None:
                    raise ValueError(f"require_configured 声明缺 is_configured 钩子（fail-closed 契约不容静默放行）")
                if not policy.is_configured():
                    return fb
            bg = policy.background if background is None else background
            guard = policy.cost_guard() if policy.cost_guard is not None else get_cost_guard()
            try:
                async with get_llm_rate_limiter().limited(caller=name, background=bg):
                    return await guard.call_with_guard(
                        lambda: fn(*args, **kwargs),
                        estimated_tokens=policy.estimated_tokens,
                        operation=policy.operation or name,
                    )
            except Exception as e:
                logger.error("%s failed: %s", name, e)
                result = _plain(fallback)
                if policy.error_classifier is not None and policy.error_hook is not None:
                    result = policy.error_hook(result, policy.error_classifier(e))
                return result
        return wrapper
    return deco


async def guarded_stream(
    policy: LLMCallPolicy,
    stream_factory: Callable[[], AsyncGenerator],
    fallback_text: str,
    *,
    caller: str = "",
) -> AsyncGenerator:
    """asyncgen 形态策略护栏（R3）：预算闸流前拦截+限流+门禁，异常落 fallback 文案。

    stream_factory 返回 async generator（get_llm_service().stream_ask(...) 调用形态）；
    门禁失败与预算超限走 fallback_text 短路（fail-closed 语义同 llm_guard 门禁段）。
    """
    name = policy.caller or caller or "llm_stream"
    try:
        if policy.init is not None and not await policy.init():
            yield fallback_text
            return
        if policy.require_configured:
            if policy.is_configured is None:
                raise ValueError("require_configured 声明缺 is_configured 钩子（fail-closed 契约不容静默放行）")
            if not policy.is_configured():
                yield fallback_text
                return
        check = await (policy.cost_guard() if policy.cost_guard is not None else get_cost_guard()).check_budget(estimated_tokens=policy.estimated_tokens)
        if not check.get("allowed"):
            logger.warning("guarded_stream %s budget blocked: %s", name, check.get("reason"))
            yield fallback_text
            return
        async with get_llm_rate_limiter().limited(caller=name, background=policy.background):
            async for chunk in stream_factory():
                yield chunk
    except Exception as e:
        logger.error("%s stream failed: %s", name, e)
        yield fallback_text
