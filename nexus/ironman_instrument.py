"""ironman 插桩：包装 chat/embed/ask/extract/chat_stream 注入 metrics/circuit/req_id。

所有业务应用直接调用 ironman 模块级函数，不经过 nexus.llm.LLMService 的路径
（如 goldenStock 直调 ironman.chat_stream），因此在 init_ironman() 完成后
包装 ironman 模块级函数，确保插桩对所有调用方生效。
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from nexus.logging import get_logger

logger = get_logger("nexus.ironman.instr")

# A4: 插桩状态（避免重复包装）
_instrumented: bool = False


def _embed_provider_key(provider: object) -> str:
    """embed 熔断键单源（r267 刀3）：显式 provider 直取，空则默认通道（同键空间 llm:）。"""
    from nexus.circuit_breaker import llm_provider_key
    return str(provider or "") or llm_provider_key(None)


def _classify_failure(exc: BaseException) -> str:
    """r270 刀8②：五面失败分类单源——provider 失败才进熔断，取消/中止/本地异常
    不连坐默认通道（旧形态全记=本地 ConfigError 也喂熔断，g321 同族）。
    返回："provider"（记熔断）|"cancelled"（不记）|"aborted"（不记）|"local"（仅 metrics）。"""
    import asyncio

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
    # r155 刀①：配额/预算拒绝=调用方本地语义，非 provider 健康度——旧形态兜底归
    # provider 喂熔断，credits 耗尽后每笔必 raise→共享默认通道 5 连败即 OPEN（全舰队
    # 通道瘫）。402 直连形态不在本归一面：pm 网关 account 级 402→trip_breaker+改道、
    # 池耗尽回 502 gateway_exhausted（gateway_service），直连厂商欠费 ProviderError(402)
    # 维持计熔断=快速失败 shedding（r155 陪审团裁决）。
    try:
        from ironman.errors import BudgetExceededError

        from nexus.credits import CreditsInsufficientError

        if isinstance(exc, (BudgetExceededError, CreditsInsufficientError)):
            return "local"
    except ImportError:  # pragma: no cover
        pass
    return "provider"


def _instrument_ironman(app_name: str) -> None:
    """包装 ironman 模块级函数，注入 metrics/circuit_breaker/req_id。幂等。"""
    global _instrumented
    if _instrumented:
        return

    import ironman as _ironman_mod

    original_chat = _ironman_mod.chat
    original_embed = _ironman_mod.embed
    original_ask = getattr(_ironman_mod, "ask", None)
    original_extract = getattr(_ironman_mod, "extract", None)
    original_chat_stream = getattr(_ironman_mod, "chat_stream", None)

    def _ctx() -> tuple:
        from nexus.context import get_request_id
        from nexus.llm_metrics import get_llm_metrics
        return (get_request_id() or "-", app_name or "unknown", get_llm_metrics(), time.monotonic())

    def _entry_circuit(llm: object) -> object:
        from nexus.circuit_breaker import get_llm_circuit, llm_provider_key
        return get_llm_circuit(llm_provider_key(llm))

    def _entry_circuit_embed(provider: object) -> object:
        from nexus.circuit_breaker import get_llm_circuit
        return get_llm_circuit(_embed_provider_key(provider))

    async def _record_embed(provider: object, error: object, response: object = None) -> None:
        from nexus.circuit_breaker import record_llm_outcome
        await record_llm_outcome(_embed_provider_key(provider), error, response)

    def _usage(result: object) -> tuple:
        usage = getattr(result, "usage", None)
        tokens = ((getattr(usage, "prompt_tokens", 0) or 0) + (getattr(usage, "completion_tokens", 0) or 0)) if usage else 0
        cached = int(getattr(usage, "cached_tokens", 0) or 0) if usage else 0
        model: str = getattr(result, "model", None) or "unknown"
        return model, tokens, cached

    def _ok(op: str, req_id: str, app: str, metrics: object, model: str, start: float, tokens: int = 0, cached_tokens: int = 0) -> float:
        latency: float = time.monotonic() - start
        metrics.record(app, model, latency, tokens=tokens, error=None, cached_tokens=cached_tokens)
        logger.info("LLM %s [req_id=%s, app=%s, model=%s, latency=%.2fs, tokens=%d]",
                    op, req_id, app, model, latency, tokens)
        return latency

    def _fail(op: str, req_id: str, app: str, metrics: object, start: float, e: Exception, model: str = "unknown") -> None:
        latency: float = time.monotonic() - start
        error_type: str = type(e).__name__
        metrics.record(app, model, latency, tokens=0, error=error_type)
        log_fn = logger.warning if error_type == "CircuitBreakerOpenError" else logger.error
        log_fn("LLM %s failed [req_id=%s, app=%s, model=%s, latency=%.2fs]: %s: %s",
               op, req_id, app, model, latency, error_type, e or "(无错误详情)")

    async def _wrapped_chat(messages: object, llm: object = None, tools: object = None) -> object:
        request_id, app, metrics, start = _ctx()
        circuit = _entry_circuit(llm)

        async def _do() -> object:
            return await original_chat(messages, llm=llm, tools=tools)  # type: ignore[misc]

        try:
            await circuit.acquire_call()
            result: object = await _do()
            await _record(llm, None, result)
            model, tokens, cached = _usage(result)
            _ok("chat", request_id, app, metrics, model, start, tokens, cached_tokens=cached)
            return result
        except Exception as e:
            if _classify_failure(e) == "provider":
                await _record(llm, e)
            else:
                # r272 P1-1：非 provider 归还配额（五面对称，chat 为终审抓出的漏面）
                await circuit.release_neutral()
            _fail("chat", request_id, app, metrics, start, e)
            raise
        except asyncio.CancelledError:
            # r272 刀27 幻影 model 改 unknown + P1-1 配额归还（chat 面）
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            await circuit.release_neutral()
            raise

    async def _wrapped_embed(
        text: object, model: object = None, provider: object = None,
        dimensions: object = None, encoding_format: object = None,
    ) -> object:
        request_id, app, metrics, start = _ctx()
        circuit = _entry_circuit_embed(provider)
        emb_model: str = f"embed:{model or 'unknown'}"
        try:
            await circuit.acquire_call()
            result: object = await original_embed(  # type: ignore[misc]
                text, model=model, provider=provider, dimensions=dimensions, encoding_format=encoding_format,
            )
            await _record_embed(provider, None, result)
            _ok("embed", request_id, app, metrics, emb_model, start)
            return result
        except Exception as e:
            if _classify_failure(e) == "provider":
                await _record_embed(provider, e)
            else:
                await circuit.release_neutral()
            _fail("embed", request_id, app, metrics, start, e, model=emb_model)
            raise
        except asyncio.CancelledError:
            # r272 刀30：embed 取消分支补齐（chat/stream 有，embed/extract 缺）
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            await circuit.release_neutral()
            raise

    async def _record(llm: object, error: object, response: object = None) -> None:
        from nexus.circuit_breaker import llm_provider_key, record_llm_outcome
        await record_llm_outcome(llm_provider_key(llm), error, response)

    async def _circuit_op(op: str, original: Callable[..., Awaitable[object]],
                          *args: object, **kwargs: object) -> object:
        request_id, app, metrics, start = _ctx()
        llm = kwargs.get("llm")
        circuit = _entry_circuit(llm)

        async def _do() -> object:
            return await original(*args, **kwargs)  # type: ignore[misc]

        try:
            await circuit.acquire_call()
            result: object = await _do()
            await _record(llm, None, result)
            model, tokens, cached = _usage(result)
            _ok(op, request_id, app, metrics, model, start, tokens, cached_tokens=cached)
            return result
        except Exception as e:
            if _classify_failure(e) == "provider":
                await _record(llm, e)
            else:
                # r155 刀②：ask 面（_circuit_op）非 provider 失败补中性归还——r272
                # P1-1「五面对称唯一漏」只修了 chat 面，本面漏网（local 失败烧
                # HALF_OPEN 探测名额）。
                await circuit.release_neutral()
            _fail(op, request_id, app, metrics, start, e)
            raise
        except asyncio.CancelledError:
            # r272 刀27（狩猎D P2）：op 名当 model=幻影维度污染 by_model，改
            # unknown（llm_telemetry 同口径）+刀30 配额归还。
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            await circuit.release_neutral()
            raise

    async def _wrapped_ask(*args: object, **kwargs: object) -> object:
        return await _circuit_op("ask", original_ask, *args, **kwargs)  # type: ignore[misc]

    async def _wrapped_extract(*args, **kwargs):
        schema_obj = kwargs.get("schema") if kwargs else None
        schema_name: str = (getattr(schema_obj, "__name__", None) or "extract") if schema_obj is not None else "raw"
        request_id, app, metrics, start = _ctx()
        llm = kwargs.get("llm")
        circuit = _entry_circuit(llm)
        try:
            await circuit.acquire_call()
            result: object = await original_extract(*args, **kwargs)  # type: ignore[misc]
            await _record(llm, None, result)
            _ok("extract", request_id, app, metrics, f"extract:{schema_name}", start)
            return result
        except Exception as e:
            # r272 刀26（双席同判）：extract 补分类门槛（第五缝漏网根治）。
            if _classify_failure(e) == "provider":
                await _record(llm, e)
            else:
                await circuit.release_neutral()
            _fail("extract", request_id, app, metrics, start, e, model="extract:unknown")
            raise
        except BaseException:
            # 刀26+刀30+终审 P2-1：取消=中性退出（配额归还+计数三面对齐）
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            await circuit.release_neutral()
            raise

    def _wrapped_stream(*args: object, **kwargs: object) -> object:
        async def _gen() -> object:
            from nexus.circuit_breaker import CircuitBreakerOpenError, llm_provider_key
            request_id, app, metrics, start = _ctx()
            llm = kwargs.get("llm")
            circuit = _entry_circuit(llm)

            try:
                await circuit.acquire_call()
            except CircuitBreakerOpenError:
                metrics.record(app, "stream", 0.0, tokens=0, error="CircuitBreakerOpenError")
                logger.warning("LLM stream blocked by open circuit [req_id=%s, app=%s, provider=%s]",
                           request_id, app, llm_provider_key(llm))
                raise

            try:
                # r271 刀1c：chunk.model/usage 采集（旧 model 恒 stream/tokens 恒 0 病行修）
                last_model, last_usage = "stream", None
                async for chunk in original_chat_stream(*args, **kwargs):  # type: ignore[misc]
                    last_model = str(getattr(chunk, "model", "") or "") or last_model
                    last_usage = chunk.usage if getattr(chunk, "usage", None) is not None else last_usage
                    yield chunk
                await _record(llm, None, None)
                u = last_usage
                total = int((getattr(u, "prompt_tokens", 0) or 0) + (getattr(u, "completion_tokens", 0) or 0)) if u else 0
                cached = int(getattr(u, "cached_tokens", 0) or 0) if u else 0
                _ok("stream", request_id, app, metrics, last_model, start, total, cached_tokens=cached)
            except Exception as e:
                if _classify_failure(e) == "provider":
                    await _record(llm, e)
                else:
                    await circuit.release_neutral()
                _fail("stream", request_id, app, metrics, start, e, model="stream")
                raise
            except asyncio.CancelledError:
                # r272 刀27 幻影 model 改 unknown + 配额归还（stream 面）
                metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
                await circuit.release_neutral()
                raise
            except BaseException:
                # r155 刀②：GeneratorExit（消费方 aclose/break 提前关闭，BaseException）
                # 穿 except Exception/CancelledError 直出=acquire 的 HALF_OPEN 探测名额
                # 只烧不还（病根 circuit_breaker.release_neutral 自述；计费面
                # _credits_stream_engine finally 同窗已兜）。中性归还后原样上抛。
                await circuit.release_neutral()
                raise

        return _gen()

    _ironman_mod.chat = _wrapped_chat
    _ironman_mod.embed = _wrapped_embed
    if original_ask is not None:
        _ironman_mod.ask = _wrapped_ask
    if original_extract is not None:
        _ironman_mod.extract = _wrapped_extract
    if original_chat_stream is not None:
        _ironman_mod.chat_stream = _wrapped_stream
    _instrument_facade_credits(app_name)
    _instrumented = True
    logger.info("ironman instrumented (5 faces + facade credits metering/charging)")


# r155 刀③：facade credits 插桩族拆至 nexus.ironman_credits_instrument（400 行门禁）——
# re-export alias 保 tests/test_credits_facade 导入面兼容（本二函数无运行期换绑，模块级
# 别名安全；_facade* 的换绑对象仍在 ironman_instrument 运行期语义内）。
from nexus.ironman_credits_instrument import (  # noqa: E402,F401
    _detect_vision_request,
    _instrument_facade_credits,
)
