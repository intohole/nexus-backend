"""LLM 调用辅助：输出纪律注入、前缀纪律装配、命名空间解析、消息转换与用量记账。"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import AsyncGenerator, Iterable, Optional

from nexus.llm_budget import PROSE_HINT, OutputMode
from nexus.llm_optimizer import CONCISENESS_HINT, JSON_ONLY_HINT
from nexus.llm_utils import LLMEmptyContentError
from nexus.logging import get_logger

logger = get_logger("nexus.llm_helpers")

_STREAM_EMPTY_MAX_ATTEMPTS: int = int(os.getenv("NEXUS_STREAM_EMPTY_MAX_ATTEMPTS", "") or 2)


def with_tail_context(user_content: str, *blocks: str) -> str:
    """前缀纪律原语：动态上下文块后置本轮用户消息尾部，system 前缀保持逐字节稳定。

    deepseek 缓存从首 token 精确匹配前缀（命中价差 46-100×），system 嵌时间戳/
    检索结果/用户记忆等每请求变化的内容会让该点之后全部击穿；多轮会话下更是
    连历史轮次缓存一并丢失。范式源：nexus-agent `_build_system/_build_tail_context`。
    """
    tail = "\n\n".join(block.strip() for block in blocks if block and block.strip())
    if not tail:
        return user_content
    return f"{user_content}\n\n{tail}" if user_content else tail


def disciplined_messages(
    system: str,
    history: Iterable[dict[str, str]],
    user_content: str,
) -> list[dict[str, str]]:
    """前缀纪律消息装配：[稳定 system] + 历史透传 + 本轮用户消息。

    与 with_tail_context 配套：动态内容一律先进尾部再传入 user_content，
    本函数不改写 history（保证跨请求消息前缀逐字节稳定）。
    """
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    for msg in history:
        role = msg.get("role", "")
        if role in ("user", "assistant"):
            messages.append({"role": role, "content": msg.get("content", "")})
    messages.append({"role": "user", "content": user_content})
    return messages


def apply_output_discipline(
    system: Optional[str],
    prompt: str,
    concise: bool,
    json_mode: bool,
    output_mode: Optional[OutputMode] = None,
) -> tuple[Optional[str], str]:
    if output_mode is None or output_mode == OutputMode.DEFAULT:
        if not concise:
            return system, prompt
        hint = JSON_ONLY_HINT if json_mode else CONCISENESS_HINT
    elif output_mode == OutputMode.CONCISE:
        hint = CONCISENESS_HINT
    elif output_mode == OutputMode.JSON:
        hint = JSON_ONLY_HINT
    elif output_mode == OutputMode.PROSE:
        hint = PROSE_HINT
    else:
        return system, prompt
    if system:
        return (system + "\n\n" + hint), prompt
    return hint, prompt


def resolve_namespace(namespace: Optional[str]) -> Optional[str]:
    if namespace:
        return namespace
    from nexus.context import get_user_id as _get_user_id
    return _get_user_id() or None


def convert_messages(
    messages: list[dict[str, str]],
    system: Optional[str],
    images: Optional[list[str]] = None,
) -> list:
    """消息转换（r30 additive）：images 非空时以 ContentPart 列表挂到**最后一条 user
    消息**尾部（文本在前、图在后）——图位置契约：永不进 system 前缀，保 deepseek
    逐字节前缀缓存稳定；带图消息由调用方（chat）绕 PromptCache，不同截图不串缓存。"""
    from ironman.types import ContentPartImage, ContentPartText, ImageURL, Message, Role

    ironman_messages: list = []
    if system:
        ironman_messages.append(Message(role=Role.SYSTEM, content=system))
    for msg in messages:
        role_str = msg.get("role", "user")
        content = msg.get("content", "")
        if role_str == "user":
            ironman_messages.append(Message(role=Role.USER, content=content))
        elif role_str == "assistant":
            ironman_messages.append(Message(role=Role.ASSISTANT, content=content))
        elif role_str == "system":
            ironman_messages.append(Message(role=Role.SYSTEM, content=content))
    urls = [u for u in (images or []) if isinstance(u, str) and u]
    if urls:
        for msg in reversed(ironman_messages):
            if msg.role == Role.USER:
                parts: list = []
                if isinstance(msg.content, str) and msg.content:
                    parts.append(ContentPartText(text=msg.content))
                parts.extend(ContentPartImage(image_url=ImageURL(url=u)) for u in urls)
                msg.content = parts
                break
    return ironman_messages


def extract_content(response: object, request_id: str = "-") -> str:
    if response.content:
        return response.content
    reasoning = getattr(response, "reasoning", None) or ""
    exc = LLMEmptyContentError(
        f"LLM returned empty content (reasoning_chars={len(reasoning)}) [req_id={request_id}]"
    )
    exc.reasoning_chars = len(reasoning)
    exc.reasoning_head = reasoning.strip()[:16]
    raise exc


def record_usage(
    metrics: object,
    app_name: str,
    response: object,
    latency: float,
    error: Optional[str],
    feature: str = "",
) -> None:
    usage = getattr(response, "usage", None)
    tokens = int(getattr(usage, "total_tokens", 0) or 0)
    cached_tokens = int(getattr(usage, "cached_tokens", 0) or 0)
    model: str = getattr(response, "model", "") or "unknown"
    cost_usd: float = float(getattr(response, "cost_usd", 0.0) or 0.0)
    metrics.record(
        app_name,
        model,
        latency,
        tokens=tokens,
        error=error,
        cached_tokens=cached_tokens,
        cost_usd=cost_usd,
        feature=feature,
    )

async def stream_chunks(
    chat_stream,
    msgs: list,
    llm_opts: object,
    usage_sink: dict | None = None,
) -> AsyncGenerator[str, None]:
    """流式调用统一引擎：think 过滤、空内容重试与用量记账。

    chat_stream 为 ironman.chat_stream；msgs/llm_opts 由调用方按
    convert_messages + LLMOptions 组装。usage_sink 传入 dict 时，
    结束后写入末次 usage 读数（input/output/cached_tokens/model/called_at），
    供流式扣费走按量通道——生成器无法 return 值，sink 是最薄回传面。
    """
    import time
    from typing import Optional as _Optional

    from nexus.context import get_request_id
    from nexus.llm_config import resolve_app_name
    from nexus.llm_metrics import get_llm_metrics
    from nexus.streaming import ThinkStreamFilter

    metrics = get_llm_metrics()
    app_name: str = resolve_app_name()
    request_id: str = get_request_id() or "-"
    start: float = time.monotonic()
    has_content: bool = False
    think_filter = ThinkStreamFilter()
    last_model: str = "unknown"
    max_attempts: int = _STREAM_EMPTY_MAX_ATTEMPTS
    # r272 刀23（狩猎C P2）：跨 attempt 累计记账——每轮 attempt 是一次真实 provider
    # 计费调用，空内容重试时旧形态 last_usage 直接覆盖=首轮 token 从 metrics 与
    # credits 扣费双双漏记（provider 已计费、ironman 正门已记账，唯独平台侧漏收）。
    # attempt 内取末帧（防流内累计帧双计），attempt 间逐字段求和。
    usage_totals: dict[str, int] = {}
    _USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "cached_tokens", "total_tokens")
    for attempt in range(max_attempts):
        attempt_usage: _Optional[object] = None
        try:
            async for chunk in chat_stream(messages=msgs, llm=llm_opts):
                if chunk.content:
                    piece = think_filter.feed(chunk.content)
                    if piece:
                        has_content = True
                        yield piece
                if chunk.usage is not None:
                    attempt_usage = chunk.usage
                if chunk.model:
                    last_model = chunk.model
        except Exception as exc:
            metrics.record(
                app_name,
                last_model,
                time.monotonic() - start,
                tokens=usage_totals.get("total_tokens", 0),
                error=type(exc).__name__,
                cached_tokens=usage_totals.get("cached_tokens", 0),
            )
            raise
        if attempt_usage is not None:
            for field in _USAGE_FIELDS:
                usage_totals[field] = usage_totals.get(field, 0) + int(getattr(attempt_usage, field, 0) or 0)
        tail = think_filter.flush()
        if tail:
            has_content = True
            yield tail
        if has_content:
            break
        if attempt + 1 < max_attempts:
            think_filter = ThinkStreamFilter()
            logger.warning(f"stream_chat: empty visible content (attempt {attempt + 1}), retrying [req_id=%s]", request_id)
    metrics.record(
        app_name,
        last_model,
        time.monotonic() - start,
        tokens=usage_totals.get("total_tokens", 0),
        error=None,
        cached_tokens=usage_totals.get("cached_tokens", 0),
    )
    if usage_sink is not None and usage_totals:
        usage_sink.update(
            {
                "input_tokens": usage_totals.get("prompt_tokens", 0),
                "output_tokens": usage_totals.get("completion_tokens", 0),
                "cached_tokens": usage_totals.get("cached_tokens", 0),
                "model": last_model,
                "called_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    if not has_content:
        logger.warning("stream_chat: no visible content after think-filter [req_id=%s]", request_id)
        yield "抱歉，本次未能生成有效回答，请换个问法或稍后重试。"
