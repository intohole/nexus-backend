"""LLM 通用工具：超时/可重试判定、重试等待解析与元叙述判定.

职责边界：本件持重试与等待解析原语；JSON 提取解析族单源在 nexus.llm_json
（同名符号在此 re-export 保持新旧导入路径等价，业务仓直引不受影响）。
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Awaitable, Callable, Optional, TypeVar

from nexus.llm_json import (  # noqa: F401
    extract_json_rows as extract_json_rows,
)
from nexus.llm_json import (  # noqa: F401
    find_balanced_json as find_balanced_json,
)
from nexus.llm_json import (  # noqa: F401
    is_llm_json_error as is_llm_json_error,
)
from nexus.llm_json import (
    json_shape_gate as json_shape_gate,
)
from nexus.llm_json import (  # noqa: F401
    parse_json_column as parse_json_column,
)
from nexus.llm_json import (
    parse_llm_json as parse_llm_json,
)
from nexus.llm_json import (
    parse_llm_json_lenient as parse_llm_json_lenient,
)
from nexus.llm_json import (  # noqa: F401
    parse_llm_json_or as parse_llm_json_or,
)
from nexus.llm_json import (  # noqa: F401
    strip_code_fence as strip_code_fence,
)

logger = logging.getLogger("nexus.llm_utils")

T = TypeVar("T")

# P1: 不可重试 4xx（除 429）；S155: +402 余额（生产 5,785 条实证重试纯放大）+499 断连无人收
_NON_RETRYABLE_STATUS_CODES: tuple[str, ...] = ("400", "401", "402", "403", "404", "422", "499")
# P1: 可重试的 HTTP 状态码（429 限流、5xx 服务端错误）
_RETRYABLE_STATUS_CODES: tuple[str, ...] = ("429", "500", "502", "503", "504")


class LLMTimeoutError(Exception):
    """LLM 调用超时异常。"""
    pass


class LLMEmptyContentError(RuntimeError):
    """LLM 返回空 content（含 reasoning-only）。reasoning 禁止兜底充当 content
    （2026-10-22 verseCraft 8 实锤整章落库）；空 content=瞬时故障（S27 实测
    thinking 吃光预算约 50% 概率），交由 with_llm_retry 重试。"""


def error_body_snippet(exc: Exception, limit: int = 500) -> str:
    response = getattr(exc, "response", None)
    if response is None:
        return ""
    try:
        text = str(response.text)
    except Exception:
        return ""
    return text[:limit]


def is_retryable_error(exc: Exception) -> bool:
    """P1: 判断异常是否值得重试。

    熔断 OPEN/确定性 4xx(除 429)/retryable=False 不可重试；超时/连接/429/5xx 可重试；
    未知错误保守重试（宁可多不漏）。
    """
    # A4.2: 熔断器 OPEN 状态：不可重试（用字符串匹配避免循环导入）
    exc_type_name: str = type(exc).__name__
    if exc_type_name == "CircuitBreakerOpenError":
        return False

    # r271 刀3b 对账：ironman 解析坏行 ProviderError(retryable=False) 不再保守白烧重试
    if getattr(exc, "retryable", None) is False:
        return False

    # r155 刀⑥：配额/预算拒绝=确定性本地语义（ironman retry_mw 同判不可重试），
    # 未知保守重试的白烧放大在配额面=S155 同族（credits 耗尽后每笔必拒）。字符串
    # 匹配同 A4.2 熔断先例（避免本模块新增导入）。
    if exc_type_name in ("CreditsInsufficientError", "BudgetExceededError"):
        return False

    # 超时错误：可重试
    if isinstance(exc, (asyncio.TimeoutError, LLMTimeoutError)):
        return True
    # 连接错误：可重试
    if isinstance(exc, (ConnectionError, OSError)):
        return True
    # httpx 连接/超时错误：可重试
    try:
        import httpx
        if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, httpx.PoolTimeout)):
            return True
        # httpx HTTPStatusError：直接读取 status_code 属性，避免字符串匹配遗漏
        if isinstance(exc, httpx.HTTPStatusError):
            code = str(exc.response.status_code)
            if code in _NON_RETRYABLE_STATUS_CODES:
                return False
            if code in _RETRYABLE_STATUS_CODES:
                return True
    except ImportError:
        pass

    msg = str(exc).lower()
    # 不可重试：4xx 客户端错误（除 429），匹配多种格式：
    #   "status_code=401" / "returned 401" / " 401:" / "'401 unauthorized'" / "error 401"
    code = _extract_status_code(msg)
    if code:
        if code in _NON_RETRYABLE_STATUS_CODES:
            return False
        if code in _RETRYABLE_STATUS_CODES:
            return True
    # 默认：未知错误重试（保守策略）
    return True


_STATUS_CODE_RE = re.compile(
    r"(?:status_code[=\s]+|returned\s+|error\s+['\"]?|http\s+|['\"])(\d{3})\b",
    re.IGNORECASE,
)


def _extract_status_code(msg: str) -> str | None:
    m = _STATUS_CODE_RE.search(msg)
    return m.group(1) if m else None


def _extract_retry_after(exc: Exception) -> float | None:
    """P3: 从异常消息中提取 retry_after（秒）。

    匹配 "retry_after": 5、retry_after=5、Retry-After: 5 等格式。
    返回 None 表示未找到。
    """
    msg = str(exc)
    patterns = [
        r'"retry_after"[:\s]+(\d+(?:\.\d+)?)',
        r"retry_after[=\s:]+(\d+(?:\.\d+)?)",
        r"Retry-After[=\s:]+(\d+(?:\.\d+)?)",
    ]
    for pattern in patterns:
        match = re.search(pattern, msg, re.IGNORECASE)
        if match:
            try:
                return float(match.group(1))
            except (ValueError, IndexError):
                pass
    return None


# r155 刀⑥拆分：元叙述判定族迁 nexus.llm_meta_narration（本文件 400 行门禁）——
# 同名符号 re-export 保持新旧导入路径等价（llm_json 拆分同款；nexus/__init__ 映射
# "is_meta_narration": "nexus.llm_utils" 经属性解析不变）。
from nexus.llm_meta_narration import (  # noqa: E402,F401
    is_meta_narration as is_meta_narration,
)


async def with_llm_retry(
    coro_fn: Callable[[], Awaitable[T]],
    timeout: float = 60.0,
    max_retries: int = 3,
    non_retryable: tuple = (),
    backoff_base: float = 2.0,
    error_backoff_base: float = 1.0,
    retry_after_cap: float = 60.0,
    backoff_jitter: float = 0.0,
) -> T:
    last_error: Exception | None = None

    def _jitter(seconds: float) -> float:
        if backoff_jitter <= 0:
            return seconds
        import random

        return max(0.0, seconds + random.uniform(-backoff_jitter, backoff_jitter))

    for attempt in range(max(1, max_retries)):
        try:
            async with asyncio.timeout(timeout):
                return await coro_fn()
        except asyncio.TimeoutError as exc:
            last_error = LLMTimeoutError(
                f"Attempt {attempt + 1}/{max_retries} timeout after {timeout}s"
            )
            logger.warning("LLM timeout, attempt %d/%d", attempt + 1, max_retries)
            if attempt == max_retries - 1:
                raise last_error from exc
            await asyncio.sleep(_jitter(backoff_base * (attempt + 1)))
        except Exception as e:
            last_error = e
            if non_retryable and isinstance(e, non_retryable):
                logger.error("LLM non-retryable (business error): %s | body=%s", e, error_body_snippet(e))
                raise
            if not is_retryable_error(e):
                logger.error("LLM non-retryable error (no retry): %s | body=%s", e, error_body_snippet(e))
                raise
            logger.error("LLM error, attempt %d/%d: %s | body=%s", attempt + 1, max_retries, e, error_body_snippet(e))
            if attempt == max_retries - 1:
                raise
            retry_after = _extract_retry_after(e)
            if retry_after is not None:
                wait_time = min(retry_after, retry_after_cap)
                logger.info("LLM rate limited, waiting %ss (retry_after)", wait_time)
                await asyncio.sleep(wait_time)
            else:
                await asyncio.sleep(_jitter(error_backoff_base * (attempt + 1)))
    if last_error is not None:
        raise last_error
    raise RuntimeError(f"with_llm_retry exhausted with no attempt made (max_retries={max_retries!r})")


def usage_summary(bills: list[dict[str, object]]) -> dict[str, object]:
    """wire 账单聚合单源（harness r109）：per-call bills（去 content 防大串驻留）+汇总列。

    cached 语义=全部 wire 调用均缓存命中；model 取末次调用。调用方（业务
    ledger/meter）逐笔消费 bills，聚合列供一步读数。
    """
    def _sum_int(key: str) -> int:
        return sum(int(b.get(key) or 0) for b in bills)

    return {
        "calls": len(bills),
        "input_tokens": _sum_int("input_tokens"),
        "output_tokens": _sum_int("output_tokens"),
        "total_tokens": _sum_int("total_tokens"),
        "cached_tokens": _sum_int("cached_tokens"),
        "cost_usd": round(sum(float(b.get("cost_usd") or 0.0) for b in bills), 6),
        "latency_ms": _sum_int("latency_ms"),
        "cached": bool(bills) and all(bool(b.get("cached")) for b in bills),
        "model": str(bills[-1].get("model") or "") if bills else "",
        "bills": bills,
    }


async def ask_json(
    llm: object,
    prompt: str,
    *,
    system: Optional[str] = None,
    root_type: type = dict,
    list_key: Optional[str] = None,
    attempts: int = 2,
    collect_usage: bool = False,
    validator: Optional[Callable[[object], object]] = None,
    retry_temperature: Optional[float] = None,
    **ask_kwargs: object,
) -> Optional[object] | tuple[Optional[object], dict[str, object]]:
    """结构化 ask 组合原语：ask → 解析 → 形状 gate → 语义校验 → 失败有界重试（绕缓存自愈）。

    舰队级收敛「LLM 输出→解析→形状检查」手搓序列（harness r64，模式首证于
    promptGenius r63 仓内 _ask_json）。与 with_llm_retry 分工：后者管传输层
    瞬时故障（超时/5xx/429），本原语管语义层契约失败（输出非合法 JSON 或
    形状不符）。gate 语义见 nexus.llm_json.json_shape_gate。

    重试纪律（harness 教训#48）：attempt>0 透传 no_cache=True——temp<=0 的
    chat 按 prompt 哈希缓存 raw 输出，同 prompt 重试会复读坏输出，绕缓存才
    自愈投毒。全败返回 None，调用方保留既有兜底语义；成功路径以一次重试的
    代价（仅失败时付出）换回整段产出。

    collect_usage=True（harness r109）：每次 wire 调用带 _want_usage=True 记账，
    返回 (数据, usage_summary) 二元组；全败同样返回 (None, usage)——失败调用
    不丢账单。服务不支持 _want_usage（返回裸 str）时按零账单容忍，解析链不变。

    validator 钩子（S295）：形状 gate 之后的语义务校验下沉原语层——校验失败
    （抛异常）时错误消息回喂进重试 prompt（定向修正），attempt>0 同样绕缓存。
    validator 返回值成为 ask_json 返回值（校验+规整合一，如 pydantic 构造
    ``validator=lambda p: Model(**p)``）。默认 None=行为与无钩子完全一致。

    retry_temperature（S296）：attempt>0 时覆盖 temperature（重试降温求稳定
    输出，语义契约失败常见于高温度随机性）。默认 None=重试沿用原 temperature，
    行为与既有调用面完全一致。

    Args:
        llm: 提供 ``ask(prompt, system=..., **kwargs)`` 的服务实例
            （nexus get_llm_service() 形态）。
        root_type: dict（默认，parse_llm_json 全梯子）或 list（lenient 解析，
            支持裸数组与截断修复）。
        list_key: list 形下优先取的键（如 ``variants``）；信封形态始终兜底。
        collect_usage: True=返回 (数据, usage) 二元组，False=仅数据（默认）。
        validator: 可选语义校验钩子（gate 之后调用）；入参 gated 产出，返回
            最终产出（可转换形态），抛异常=校验失败（消息回喂重试）。
        retry_temperature: 可选重试档温度（仅 attempt>0 生效·首试永不降温）。
        ask_kwargs: 透传 llm.ask（temperature/max_tokens/task_type/timeout 等）。
    """
    total = max(1, attempts)
    bills: list[dict[str, object]] = []
    current_prompt = prompt
    validator_err = ""
    for attempt in range(total):
        kwargs = dict(ask_kwargs)
        if attempt > 0:
            kwargs.setdefault("no_cache", True)
            if retry_temperature is not None:
                kwargs["temperature"] = retry_temperature
        if collect_usage:
            kwargs["_want_usage"] = True
        raw = await llm.ask(current_prompt, system=system, **kwargs)  # type: ignore[attr-defined]
        raw_text: object = raw
        if collect_usage:
            if isinstance(raw, dict):
                bills.append({k: v for k, v in raw.items() if k != "content"})
                raw_text = str(raw.get("content") or "")
            else:
                # 服务不支持 _want_usage（裸 str）：记零值账单桩，保持
                # bills 数==wire 调用数不变量（逐笔记账消费方依赖），零 token 非捏造。
                bills.append({"input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                              "cached_tokens": 0, "cost_usd": 0.0, "latency_ms": 0,
                              "cached": False, "model": ""})
                raw_text = str(raw)
        if root_type is dict:
            parsed = parse_llm_json(raw_text, fallback=None)
        else:
            parsed = parse_llm_json_lenient(raw_text)
        gated = json_shape_gate(parsed, root_type, list_key)
        if gated is not None:
            if validator is None:
                return (gated, usage_summary(bills)) if collect_usage else gated
            try:
                validated = validator(gated)
            except Exception as exc:
                validator_err = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                logger.warning(
                    "ask_json validator failed, attempt %d/%d: %s",
                    attempt + 1, total, validator_err,
                )
            else:
                return (validated, usage_summary(bills)) if collect_usage else validated
            current_prompt = (
                f"{prompt}\n\n上一轮输出未通过校验（{validator_err}），"
                "请修正后重新输出完整 JSON，不要任何额外文字。"
            )
            continue
        logger.warning(
            "ask_json shape gate failed, attempt %d/%d (root_type=%s, list_key=%s)",
            attempt + 1, total, root_type.__name__, list_key,
        )
    return (None, usage_summary(bills)) if collect_usage else None


async def chat_json(
    llm: object,
    messages: list[dict[str, str]],
    *,
    system: Optional[str] = None,
    root_type: type = dict,
    list_key: Optional[str] = None,
    attempts: int = 2,
    **chat_kwargs: object,
) -> Optional[object]:
    """结构化 chat 组合原语：ask_json 的 messages 形孪生（harness r66）。

    与 ask_json 同一契约：chat → 解析 → 形状 gate → 失败有界重试
    （attempt>0 绕缓存自愈），全败返回 None。与 with_llm_retry 分工同
    ask_json——本原语只管语义层契约失败。消费面经 LLMService.chat_json
    委托免费升级（suki 5 处+nexus-agent 3 处，r66 census 实测）。

    Args:
        llm: 提供 ``chat(messages, system=..., **kwargs)`` 的服务实例（duck-type
            双名兼容，走查 P3-3：优先 _chat 内部底座，回退公开名 chat——外部宿主
            仿制 LLMService 最小面时两形态均可）。
        messages: chat 形消息列表（稳定 system 前缀置顶，动态内容后置）。
        root_type / list_key / attempts: 语义同 ask_json。
        chat_kwargs: 透传 llm.chat/_chat（temperature/model/namespace/timeout 等）。
    """
    total = max(1, attempts)
    chat_fn = getattr(llm, "_chat", None) or llm.chat  # type: ignore[attr-defined]
    for attempt in range(total):
        kwargs = dict(chat_kwargs)
        if attempt > 0:
            kwargs.setdefault("no_cache", True)
        raw = await chat_fn(messages, system=system, **kwargs)
        if root_type is dict:
            parsed = parse_llm_json(raw, fallback=None)
        else:
            parsed = parse_llm_json_lenient(raw)
        gated = json_shape_gate(parsed, root_type, list_key)
        if gated is not None:
            return gated
        logger.warning(
            "chat_json shape gate failed, attempt %d/%d (root_type=%s, list_key=%s)",
            attempt + 1, total, root_type.__name__, list_key,
        )
    return None

__all__ = ["is_retryable_error"]
