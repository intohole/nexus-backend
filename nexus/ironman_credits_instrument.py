"""ironman facade 层 credits 计量/计费插桩（r155 刀③ 自 ironman_instrument 拆出——
400 行门禁；语义不变，ironman_instrument 以 re-export alias 保公开名兼容）。"""
from __future__ import annotations

import time

from nexus.logging import get_logger

logger = get_logger("nexus.ironman.credits_instr")


def _detect_vision_request(request: object) -> bool:
    """请求含图（模型名带 vision 或消息含图片分片）→ kind=vision。"""
    if "vision" in str(getattr(request, "model", "") or "").lower():
        return True
    try:
        for msg in (getattr(request, "messages", None) or []):
            content = getattr(msg, "content", None)
            for part in (content or [] if isinstance(content, list) else []):
                if str(getattr(part, "type", "") or "") in ("image_url", "image") or hasattr(part, "image_url"):
                    return True
    except Exception:
        pass
    return False


def _instrument_facade_credits(app_name: str) -> None:
    """ironman facade 层计量+计费（绕过 LLMService 统一归账）。_execute=非流式唯一
    执行点（三命名空间换绑覆盖函数内 from-import）；_stream_engine=流式唯一引擎；
    LLMService 出口 credits_gateway_handled() 防双计；全程 fail-open。"""
    import ironman._facade as facade_pkg
    import ironman._facade_core as facade_core
    import ironman._facade_stream as facade_stream
    import ironman._facade_vision as facade_vision

    original_execute = facade_core._execute
    original_stream_engine = facade_stream._stream_engine

    async def _safe_preflight(kind: str, model: str) -> None:
        from nexus.credits import CreditsInsufficientError, get_credits_service
        try:
            await get_credits_service().gateway_preflight(kind, model=model)
        except CreditsInsufficientError:
            raise
        except Exception as exc:
            logger.debug("facade 计费预检失败(放行): %s", exc)

    def _usage_from_usage(usage: object) -> dict | None:
        if usage is None:
            return None
        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        if input_tokens <= 0 and output_tokens <= 0:
            return None
        return {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": int(getattr(usage, "cached_tokens", 0) or 0),
            "called_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        }

    async def _meter_charge(
        kind: str, request_id: str, model: str, response: object, latency_s: float,
        usage: dict | None = None,
    ) -> None:
        try:
            from nexus.credits import get_credits_service, report_llm_usage

            await report_llm_usage(
                app_name=app_name, kind=kind, request_id=request_id,
                response=response, latency_s=latency_s,
            )
            service = get_credits_service()
            if service.gateway_feature(kind):
                await service.auto_charge_llm(
                    kind=kind, app_name=app_name, request_id=request_id, model=model,
                    usage=usage if usage is not None else _usage_from_usage(getattr(response, "usage", None)),
                )
        except Exception as exc:
            logger.debug("facade 计量计费失败(忽略): %s", exc)

    async def _credits_execute(request: object, provider_name: object = None) -> object:
        from nexus.credits import gateway_handled

        if gateway_handled():
            return await original_execute(request, provider_name)  # type: ignore[misc]
        from nexus.context import get_request_id

        kind = "vision" if _detect_vision_request(request) else "chat"
        model = str(getattr(request, "model", "") or "")
        await _safe_preflight(kind, model)
        start = time.monotonic()
        result = await original_execute(request, provider_name)  # type: ignore[misc]
        await _meter_charge(
            kind, get_request_id() or "-", str(getattr(result, "model", "") or model),
            result, time.monotonic() - start,
        )
        return result

    def _credits_stream_engine(request: object, llm_opts: object, kind: str = "chat_stream",
                               *args: object, **kwargs: object) -> object:
        async def _gen() -> object:
            from nexus.context import get_request_id
            from nexus.credits import gateway_handled

            if gateway_handled():
                async for chunk in original_stream_engine(request, llm_opts, kind, *args, **kwargs):  # type: ignore[misc]
                    yield chunk
                return
            feature_kind = "vision" if kind == "stream_vision" else "chat"
            model = str(getattr(request, "model", "") or "")
            await _safe_preflight(feature_kind, model)
            start = time.monotonic()
            produced = False
            last_usage = None
            try:
                async for chunk in original_stream_engine(request, llm_opts, kind, *args, **kwargs):  # type: ignore[misc]
                    if getattr(chunk, "content", ""):
                        produced = True
                    if getattr(chunk, "usage", None) is not None:
                        last_usage = chunk.usage
                    yield chunk
            finally:
                if produced:
                    if last_usage is None:
                        # r270 刀8③：断连零账显影（已产字节白交付、usage 未达，不发明计费）
                        logger.warning("stream 断连零账（已产字节无 usage chunk，按 0 计费）: kind=%s", feature_kind)
                    await _meter_charge(feature_kind, get_request_id() or "-", model, None,
                                        time.monotonic() - start, usage=_usage_from_usage(last_usage))

        return _gen()

    facade_core._execute = _credits_execute  # type: ignore[assignment]
    facade_pkg._execute = _credits_execute  # type: ignore[assignment]
    facade_vision._execute = _credits_execute  # type: ignore[assignment]
    facade_stream._stream_engine = _credits_stream_engine  # type: ignore[assignment]
    logger.info("ironman facade credits instrumented (_execute ×3 + _stream_engine wrapped with metering/charging)")
