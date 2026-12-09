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
    """历史导入面兼容：分类实现单源=nexus.llm_failure.classify_llm_failure。"""
    from nexus.llm_failure import classify_llm_failure

    return classify_llm_failure(exc)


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
        from nexus.circuit_breaker import llm_provider_key
        from nexus.circuit_guard import run_guarded

        request_id, app, metrics, start = _ctx()
        circuit = _entry_circuit(llm)

        async def _do() -> object:
            return await original_chat(messages, llm=llm, tools=tools)  # type: ignore[misc]

        try:
            result: object = await run_guarded(circuit, llm_provider_key(llm), _do)
            model, tokens, cached = _usage(result)
            _ok("chat", request_id, app, metrics, model, start, tokens, cached_tokens=cached)
            return result
        except Exception as e:
            _fail("chat", request_id, app, metrics, start, e)
            raise
        except asyncio.CancelledError:
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            raise

    async def _wrapped_embed(
        text: object, model: object = None, provider: object = None,
        dimensions: object = None, encoding_format: object = None,
    ) -> object:
        from nexus.circuit_guard import run_guarded

        request_id, app, metrics, start = _ctx()
        circuit = _entry_circuit_embed(provider)
        emb_model: str = f"embed:{model or 'unknown'}"

        async def _do() -> object:
            return await original_embed(  # type: ignore[misc]
                text, model=model, provider=provider, dimensions=dimensions, encoding_format=encoding_format,
            )

        try:
            result: object = await run_guarded(circuit, _embed_provider_key(provider), _do)
            _ok("embed", request_id, app, metrics, emb_model, start)
            return result
        except Exception as e:
            _fail("embed", request_id, app, metrics, start, e, model=emb_model)
            raise
        except asyncio.CancelledError:
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            raise

    async def _circuit_op(op: str, original: Callable[..., Awaitable[object]],
                          *args: object, **kwargs: object) -> object:
        from nexus.circuit_breaker import llm_provider_key
        from nexus.circuit_guard import run_guarded

        request_id, app, metrics, start = _ctx()
        llm = kwargs.get("llm")
        circuit = _entry_circuit(llm)

        async def _do() -> object:
            return await original(*args, **kwargs)  # type: ignore[misc]

        try:
            result: object = await run_guarded(circuit, llm_provider_key(llm), _do)
            model, tokens, cached = _usage(result)
            _ok(op, request_id, app, metrics, model, start, tokens, cached_tokens=cached)
            return result
        except Exception as e:
            _fail(op, request_id, app, metrics, start, e)
            raise
        except asyncio.CancelledError:
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            raise

    async def _wrapped_ask(*args: object, **kwargs: object) -> object:
        return await _circuit_op("ask", original_ask, *args, **kwargs)  # type: ignore[misc]

    async def _wrapped_extract(*args, **kwargs):
        from nexus.circuit_breaker import llm_provider_key
        from nexus.circuit_guard import run_guarded

        schema_obj = kwargs.get("schema") if kwargs else None
        schema_name: str = (getattr(schema_obj, "__name__", None) or "extract") if schema_obj is not None else "raw"
        request_id, app, metrics, start = _ctx()
        llm = kwargs.get("llm")
        circuit = _entry_circuit(llm)

        async def _do() -> object:
            return await original_extract(*args, **kwargs)  # type: ignore[misc]

        try:
            result: object = await run_guarded(circuit, llm_provider_key(llm), _do)
            _ok("extract", request_id, app, metrics, f"extract:{schema_name}", start)
            return result
        except Exception as e:
            _fail("extract", request_id, app, metrics, start, e, model="extract:unknown")
            raise
        except BaseException:
            metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
            raise

    def _wrapped_stream(*args: object, **kwargs: object) -> object:
        async def _gen() -> object:
            from nexus.circuit_breaker import llm_provider_key
            from nexus.circuit_guard import stream_guarded

            request_id, app, metrics, start = _ctx()
            llm = kwargs.get("llm")
            circuit = _entry_circuit(llm)
            guarded = stream_guarded(circuit, llm_provider_key(llm), original_chat_stream(*args, **kwargs))  # type: ignore[misc]

            try:
                # r271 刀1c：chunk.model/usage 采集（旧 model 恒 stream/tokens 恒 0 病行修）
                last_model, last_usage = "stream", None
                async for chunk in guarded:
                    last_model = str(getattr(chunk, "model", "") or "") or last_model
                    last_usage = chunk.usage if getattr(chunk, "usage", None) is not None else last_usage
                    yield chunk
                u = last_usage
                total = int((getattr(u, "prompt_tokens", 0) or 0) + (getattr(u, "completion_tokens", 0) or 0)) if u else 0
                cached = int(getattr(u, "cached_tokens", 0) or 0) if u else 0
                _ok("stream", request_id, app, metrics, last_model, start, total, cached_tokens=cached)
            except Exception as e:
                _fail("stream", request_id, app, metrics, start, e, model="stream")
                raise
            except asyncio.CancelledError:
                metrics.record(app, "unknown", time.monotonic() - start, tokens=0, error="cancelled")
                raise
            except BaseException:
                # GeneratorExit（消费方 aclose/break）：显式关闭守卫生成器，让其
                # finally 走中性归还探测配额（async for 不会自动 aclose 内层）
                raise
            finally:
                aclose = getattr(guarded, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except Exception:
                        pass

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
