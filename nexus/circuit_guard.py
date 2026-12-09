"""熔断守卫单源：非流式/流式两形态的 acquire→分类记账→成功记账。

六面（instrument 五缝 + harness executor + LLMCore 主链）共用同一纪律：
provider 失败才记熔断；本地/配额失败中性归还探测配额；裸取消中性归还；
外部超时（cancelling>0）按失败记账（保守口径，r155/r270/r272 判例）。
"""
from __future__ import annotations

import asyncio
from typing import AsyncIterator, Awaitable, Callable, TypeVar

from nexus import circuit_breaker
from nexus.circuit_breaker import CircuitBreaker

T = TypeVar("T")
FailureClassifier = Callable[[BaseException], str]


async def _record(key: str, error: BaseException | None, response: object = None) -> str:
    # 函数体属性查找：宿主/测试换绑 circuit_breaker.record_llm_outcome 必须命中
    return await circuit_breaker.record_llm_outcome(key, error, response)


def _classifier(classify: FailureClassifier | None) -> FailureClassifier:
    if classify is not None:
        return classify
    from nexus.llm_failure import classify_llm_failure

    return classify_llm_failure


async def run_guarded(
    circuit: CircuitBreaker,
    entry_key: str,
    fn: Callable[[], Awaitable[T]],
    *,
    classify: FailureClassifier | None = None,
) -> T:
    classifier = _classifier(classify)
    await circuit.acquire_call()
    try:
        result = await fn()
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if task is not None and task.cancelling() > 0:
            await _record(entry_key, TimeoutError("LLM call cancelled (likely timeout)"))
        else:
            await circuit.release_neutral()
        raise
    except Exception as exc:
        if classifier(exc) == "provider":
            await _record(entry_key, exc)
        else:
            await circuit.release_neutral()
        raise
    await _record(entry_key, None, result)
    return result


async def stream_guarded(
    circuit: CircuitBreaker,
    entry_key: str,
    agen: AsyncIterator[T],
    *,
    classify: FailureClassifier | None = None,
) -> AsyncIterator[T]:
    """OPEN 预检短路 + 自然结束成功记账 + 断连中性归还 + 内层显式 aclose。"""
    classifier = _classifier(classify)
    await circuit.acquire_call()
    completed = False
    try:
        async for item in agen:
            yield item
        completed = True
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if task is not None and task.cancelling() > 0:
            await _record(entry_key, TimeoutError("LLM stream cancelled (likely timeout)"))
        else:
            await circuit.release_neutral()
        raise
    except GeneratorExit:
        await circuit.release_neutral()
        raise
    except Exception as exc:
        if classifier(exc) == "provider":
            await _record(entry_key, exc)
        else:
            await circuit.release_neutral()
        raise
    finally:
        aclose = getattr(agen, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:
                pass
    if completed:
        await _record(entry_key, None, None)
