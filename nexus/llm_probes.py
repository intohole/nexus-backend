"""LLM 探针与旁路调用族：probe_ping（业务探针 llm 问标准实现）、extract、embed."""
from __future__ import annotations

import time
from typing import Optional

from nexus.circuit_breaker import record_llm_outcome
from nexus.llm_runtime import (
    canonicalize_task_type,
    charge as _charge,
    configure_ironman,
    convert_messages,
    credits_gateway_handled,
    effective_retries,
    extract_content,
    get_llm_circuit,
    get_logger,
    get_request_id,
    llm_provider_key,
    llm_telemetry,
    meter as _meter,
    preflight as _preflight,
    record_usage,
    resolve_app_name,
    resolve_effective_budget,
    with_llm_retry,
)

logger = get_logger("nexus.llm")

# r264 刀D：embed 回执维度守底状态（warn-once 去重键+计数器；进程内观测态非业务态）
_EMBED_DIM_WARN_SEEN: set[tuple[int, int]] = set()
_EMBED_DIM_WARN_COUNT: dict[str, int] = {"warnings": 0}


def _usage_from_tokens(tok_usage: object, model: str) -> Optional[dict]:
    """extract 聚合 usage → 网关计费原料（prompt/completion/cached + 实际模型名）。"""
    prompt_tokens = int(getattr(tok_usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(tok_usage, "completion_tokens", 0) or 0)
    if prompt_tokens <= 0 and completion_tokens <= 0:
        return None
    from datetime import datetime, timezone
    return {
        "input_tokens": prompt_tokens,
        "output_tokens": completion_tokens,
        "cached_tokens": int(getattr(tok_usage, "cached_tokens", 0) or 0),
        "model": str(model or ""),
        "called_at": datetime.now(timezone.utc).isoformat(),
    }


def _usage_from_embed(embed_usage: object) -> Optional[dict]:
    """embed EmbedUsage → 网关计费原料（输入侧计费，输出恒 0）。"""
    prompt_tokens = int(getattr(embed_usage, "prompt_tokens", 0) or 0)
    if prompt_tokens <= 0:
        return None
    from datetime import datetime, timezone
    return {
        "input_tokens": prompt_tokens,
        "output_tokens": 0,
        "cached_tokens": 0,
        "model": str(getattr(embed_usage, "model", "") or ""),
        "called_at": datetime.now(timezone.utc).isoformat(),
    }


def _check_embed_dimensions(result: Optional[list[list[float]]]) -> None:
    """embed 回执维度 vs Lion embedding_dimensions warn-only 守底（r264 刀D）。

    r70 生产事故（2048 vs 1024 dim 漂移）判例线：配置侧在码（ironman bootstrap
    装配 EmbeddingConfig.dimensions+wire payload 下发），回执侧此前零校验。
    期望值缺席（未配 dimensions）=skip 不 warn；warn-once 每进程每
    (expected, actual) 组合首次（漂移场景禁恒刷日志）。恒不拦截（S200 判例：
    warn-only 恒不拦，enforce 切换严禁自动翻转，触发器窗归属后续）。
    """
    if not result:
        return
    try:
        expected: object = None
        try:
            from nexus.ironman import get_bootstrap

            expected = getattr(getattr(get_bootstrap(), "config", None), "embedding_default", None)
            expected = getattr(expected, "dimensions", None)
        except Exception:
            return
        if not expected:
            return
        actual = len(result[0])
        if actual == int(expected):
            return
        key = (int(expected), actual)
        if key in _EMBED_DIM_WARN_SEEN:
            return
        _EMBED_DIM_WARN_SEEN.add(key)
        _EMBED_DIM_WARN_COUNT["warnings"] += 1
        logger.warning(
            "embed dimension mismatch: expected=%d actual=%d "
            "(Lion embedding_dimensions 配置在码而回执漂移——r70 判例线；"
            "warn-only 不拦，向量消费方自行核对兼容性)",
            int(expected),
            actual,
        )
    except Exception:
        # 守底永不反咬（走查 P3-4）：守底自身异常吞掉，不把成功 embed 转失败
        return


class LLMProbesMixin:
    async def probe_ping(self, prompt: str = "ping", timeout: float = 20.0) -> dict[str, object]:
        """探针专用 ping（业务探针契约 llm 问的标准实现），不抛异常。

        与 ask() 的三点差异：no_cache 旁路响应缓存（缓存命中=探针失明，永不
        感知真实故障）；content 或 reasoning 非空均判链路活着（推理模型
        max_tokens 被 reasoning 耗尽时 content 为空是预算伪影，不是链路故障，
        DeepSeek-R1 族教科书坑）；零重试（探针要即时真相，重试会放大故障期流量）。
        返回 {ok, reply_head, reasoning_only, latency_ms, model, error}。
        """
        await configure_ironman()
        from ironman import chat as _chat
        from ironman.types import LLMOptions

        request_id: str = get_request_id() or "-"
        app_name: str = resolve_app_name()
        await _preflight("chat")
        opts = LLMOptions(max_tokens=16, temperature=0.7, no_cache=True,
                          extra={"task_type": "probe"})
        ironman_messages = convert_messages([{"role": "user", "content": prompt}], None)
        entry_key = llm_provider_key(opts)
        entry_circuit = get_llm_circuit(entry_key)
        started: float = time.monotonic()

        async def _do() -> object:
            with credits_gateway_handled():
                return await _chat(messages=ironman_messages, llm=opts)

        try:
            async with llm_telemetry("chat", app_name, request_id) as (metrics, start):
                async def _do_with_circuit() -> object:
                    await entry_circuit.acquire_call()
                    try:
                        response: object = await _do()
                    except Exception as e:
                        await record_llm_outcome(entry_key, e)
                        raise
                    await record_llm_outcome(entry_key, None, response)
                    content = (getattr(response, "content", "") or "").strip()
                    reasoning = (getattr(response, "reasoning", "") or "").strip()
                    if not content and not reasoning:
                        extract_content(response, request_id)
                    return response

                response: object = await with_llm_retry(_do_with_circuit, timeout, 0)
                content = (getattr(response, "content", "") or "").strip()
                reasoning = (getattr(response, "reasoning", "") or "").strip()
                reasoning_only = not content
                head = content[:16] or reasoning[:16]
                record_usage(metrics, app_name, response, time.monotonic() - start, None)
                await _charge("chat", app_name, request_id, model=str(getattr(response, "model", "") or ""))
                return {
                    "ok": True,
                    "reply_head": head,
                    "reasoning_only": reasoning_only,
                    "latency_ms": int((time.monotonic() - started) * 1000),
                    "model": str(getattr(response, "model", "") or ""),
                    "error": "",
                }
        except Exception as exc:
            return {
                "ok": False,
                "reply_head": "",
                "reasoning_only": False,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "model": "",
                "error": f"{type(exc).__name__}: {exc}"[:200],
            }

    async def extract(
        self,
        prompt: str,
        schema: Optional[type] = None,
        timeout: float = 60.0,
        max_retries: int = 3,
        raise_on_error: bool = False,
        feature: str = "",
        task_type: Optional[str] = None,
    ) -> Optional[object]:
        await configure_ironman()
        try:
            from ironman import extract_with_usage as _extract_usage
        except ImportError:
            _extract_usage = None
        from ironman import extract as _extract_plain
        from ironman.types import LLMOptions

        canonical_task_type: Optional[str] = canonicalize_task_type(task_type)
        budget_max, budget_temp, _, _, _ = resolve_effective_budget(
            canonical_task_type, None, None, None
        )

        request_id: str = get_request_id() or "-"
        app_name: str = resolve_app_name()
        entry_key = llm_provider_key(None)
        entry_circuit = get_llm_circuit(entry_key)
        await _preflight("extract")

        async def _do() -> object:
            with credits_gateway_handled():
                llm_opts = LLMOptions(
                    temperature=budget_temp,
                    max_tokens=budget_max,
                    extra={"task_type": canonical_task_type} if canonical_task_type else None,
                )
                if _extract_usage is not None:
                    data, tok_usage, used_model = await _extract_usage(
                        prompt=prompt, schema=schema, llm=llm_opts
                    )
                    return (data, tok_usage, used_model)
                return (await _extract_plain(prompt=prompt, schema=schema, llm=llm_opts), None, "")

        try:
            async with llm_telemetry("extract", app_name, request_id) as (metrics, start):
                async def _do_with_circuit() -> object:
                    await entry_circuit.acquire_call()
                    try:
                        result: object = await _do()
                    except Exception as e:
                        await record_llm_outcome(entry_key, e)
                        raise
                    await record_llm_outcome(entry_key, None, result)
                    return result
                result, tok_usage, used_model = await with_llm_retry(
                    _do_with_circuit, timeout, effective_retries(max_retries)
                )
                metrics.record(app_name, "unknown", time.monotonic() - start, tokens=int(getattr(tok_usage, "total_tokens", 0) or 0), error=None)
                await _meter("extract", app_name, request_id, start=start, feature=feature)
                await _charge("extract", app_name, request_id, model=used_model,
                              usage=_usage_from_tokens(tok_usage, used_model))
                logger.info(
                    "LLM extract completed [req_id=%s, app=%s, latency=%.2fs]",
                    request_id, app_name, time.monotonic() - start,
                )
                return result
        except Exception:
            if raise_on_error:
                raise
            return None

    async def embed(
        self,
        texts: list[str],
        timeout: float = 60.0,
        max_retries: int = 3,
        raise_on_error: bool = False,
        feature: str = "",
    ) -> Optional[list[list[float]]]:
        await configure_ironman()
        try:
            from ironman.tracing.request_scope import set_outbound_request_id

            from nexus.trace import ensure_request_id

            set_outbound_request_id(ensure_request_id())
        except ImportError:
            pass
        try:
            from ironman import embed_with_usage as _embed_usage
        except ImportError:
            _embed_usage = None
        from ironman import embed as _embed_plain

        app_name: str = resolve_app_name()
        request_id: str = get_request_id() or "-"
        await _preflight("embed")

        async def _do() -> object:
            with credits_gateway_handled():
                if _embed_usage is not None:
                    return await _embed_usage(text=texts)
                return (await _embed_plain(text=texts), None)

        try:
            vectors, embed_usage = await with_llm_retry(_do, timeout, effective_retries(max_retries))
            _check_embed_dimensions(vectors)
            await _meter("embed", app_name, request_id, calls=len(texts) or 1, feature=feature)
            await _charge("embed", app_name, request_id,
                          model=str(getattr(embed_usage, "model", "") or ""),
                          usage=_usage_from_embed(embed_usage))
            return vectors
        except Exception as e:
            logger.error("Embed failed: %s: %s", type(e).__name__, e or "(无错误详情)")
            if raise_on_error:
                raise
            return None
