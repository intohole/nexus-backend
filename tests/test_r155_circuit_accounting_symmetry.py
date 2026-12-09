"""r155 守底：熔断记账对称性（配额中性化+ask 面归还+GeneratorExit 泄漏）+retry 特判。

背景（r155 勘察定谳）：
- CreditsInsufficientError/BudgetExceededError 落 _classify_failure provider 档喂熔断
  ——credits 耗尽后每笔必 raise，共享默认通道 5 连败即 OPEN=全舰队通道瘫（旧码红）。
- _circuit_op（ask 面）非 provider 分支缺 release_neutral——r272 P1-1「五面对称唯一漏」
  判词与代码互斥（chat/embed/extract/stream 四面都有，ask 面漏）。
- _wrapped_stream._gen 无 finally：GeneratorExit（消费方 aclose/break）穿两个 except
  直出=acquire 的 HALF_OPEN 探测名额只烧不还（病根 circuit_breaker.release_neutral 自述；
  计费面 _credits_stream_engine finally 同窗已兜）。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest


# ---------------------------------------------------------------------------
# 刀① 分类面
# ---------------------------------------------------------------------------


def test_quota_errors_classified_local():
    """配额/预算拒绝=调用方本地语义（credits 耗尽每笔必拒，非 provider 健康度）。"""
    from ironman.errors import BudgetExceededError
    from nexus.credits import CreditsInsufficientError
    from nexus.ironman_instrument import _classify_failure

    assert _classify_failure(CreditsInsufficientError("余额不足")) == "local"
    assert _classify_failure(BudgetExceededError("daily cap")) == "local"


def test_provider_error_still_provider():
    """直连 402（厂商欠费）维持 provider 档=快速失败 shedding（r155 裁决：不中性化）。"""
    from ironman.errors import ProviderError
    from nexus.ironman_instrument import _classify_failure

    assert _classify_failure(ProviderError(provider="x", message="402 balance", status_code=402)) == "provider"


# ---------------------------------------------------------------------------
# 刀①② 包装面（真 instrument 驱动，前后快照全量还原）
# ---------------------------------------------------------------------------


class _FakeCircuit:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def acquire_call(self) -> None:
        self.calls.append("acquire")

    async def release_neutral(self) -> None:
        self.calls.append("release_neutral")

    async def record_outcome(self, error: object) -> None:  # pragma: no cover - 经 _record 间接
        self.calls.append("record")


def _instrument_snapshot():
    import ironman as im
    import ironman._facade as fp
    import ironman._facade_core as fc
    import ironman._facade_stream as fs
    import ironman._facade_vision as fv

    return (im.chat, getattr(im, "ask", None), getattr(im, "chat_stream", None),
            fp._execute, fc._execute, fv._execute, fs._stream_engine)


def _restore(snapshot) -> None:
    import ironman as im
    import ironman._facade as fp
    import ironman._facade_core as fc
    import ironman._facade_stream as fs
    import ironman._facade_vision as fv

    im.chat, im.ask, im.chat_stream, fp._execute, fc._execute, fv._execute, fs._stream_engine = snapshot


@pytest.mark.asyncio
async def test_wrapped_chat_quota_failure_neutral(monkeypatch):
    """chat 面吃 CreditsInsufficientError：不记熔断+中性归还+原样上抛（旧码=记失败烧通道）。"""
    import ironman as im
    import nexus.circuit_breaker as cb
    import nexus.ironman_instrument as instr
    from nexus.credits import CreditsInsufficientError

    snapshot = _instrument_snapshot()
    fake = _FakeCircuit()
    recorded: list[object] = []

    async def _fake_record(key, error, response=None):  # noqa: ANN001
        recorded.append(error)

    async def _stub_chat(messages, llm=None, tools=None):
        raise CreditsInsufficientError("余额不足")

    monkeypatch.setattr(cb, "get_llm_circuit", lambda key: fake)
    monkeypatch.setattr(cb, "record_llm_outcome", _fake_record)
    monkeypatch.setattr(im, "chat", _stub_chat)
    try:
        instr._instrumented = False
        instr._instrument_ironman("r155-test")
        with pytest.raises(CreditsInsufficientError):
            await im.chat([{"role": "user", "content": "hi"}])
    finally:
        _restore(snapshot)
        instr._instrumented = False

    assert "acquire" in fake.calls
    assert "release_neutral" in fake.calls, f"配额拒绝应中性归还，实得 {fake.calls}"
    assert recorded == [], f"配额拒绝不得喂熔断记账，实得 {recorded}"


@pytest.mark.asyncio
async def test_wrapped_ask_local_failure_returns_probe_quota(monkeypatch):
    """ask 面（_circuit_op）非 provider 失败须 release_neutral——r272 P1-1 唯一漏判词兑现。"""
    import ironman as im
    import nexus.circuit_breaker as cb
    import nexus.ironman_instrument as instr

    snapshot = _instrument_snapshot()
    fake = _FakeCircuit()
    recorded: list[object] = []

    async def _fake_record(key, error, response=None):  # noqa: ANN001
        recorded.append(error)

    async def _stub_ask(*args, **kwargs):
        from pydantic import BaseModel, ValidationError

        class M(BaseModel):
            a: int

        M(a="bad")  # type: ignore[arg-type]

    monkeypatch.setattr(cb, "get_llm_circuit", lambda key: fake)
    monkeypatch.setattr(cb, "record_llm_outcome", _fake_record)
    monkeypatch.setattr(im, "ask", _stub_ask)
    try:
        instr._instrumented = False
        instr._instrument_ironman("r155-test")
        from pydantic import ValidationError as _VE

        with pytest.raises(_VE):
            await im.ask("hi")
    finally:
        _restore(snapshot)
        instr._instrumented = False

    assert "acquire" in fake.calls
    assert "release_neutral" in fake.calls, f"ask 面 local 失败应归还探测配额，实得 {fake.calls}"


@pytest.mark.asyncio
async def test_wrapped_stream_generator_exit_returns_probe_quota(monkeypatch):
    """消费方 aclose/break（GeneratorExit）穿 except 直出——须中性归还（旧码=名额烧穿）。"""
    import ironman as im
    import nexus.circuit_breaker as cb
    import nexus.ironman_instrument as instr

    snapshot = _instrument_snapshot()
    fake = _FakeCircuit()
    recorded: list[object] = []

    async def _fake_record(key, error, response=None):  # noqa: ANN001
        recorded.append(error)

    async def _stub_stream(messages, llm=None):
        yield SimpleNamespace(content="一", model="m", usage=None)
        yield SimpleNamespace(content="二", model="m", usage=None)

    monkeypatch.setattr(cb, "get_llm_circuit", lambda key: fake)
    monkeypatch.setattr(cb, "record_llm_outcome", _fake_record)
    monkeypatch.setattr(im, "chat_stream", _stub_stream)
    try:
        instr._instrumented = False
        instr._instrument_ironman("r155-test")
        agen = im.chat_stream([{"role": "user", "content": "hi"}])
        async for _chunk in agen:
            break
        await agen.aclose()
    finally:
        _restore(snapshot)
        instr._instrumented = False

    assert "acquire" in fake.calls
    assert "release_neutral" in fake.calls, f"GeneratorExit 应中性归还探测配额，实得 {fake.calls}"
    assert recorded == [], f"提前关闭不得计熔断/记账，实得 {recorded}"


# ---------------------------------------------------------------------------
# 刀⑥ retry 域特判
# ---------------------------------------------------------------------------


def test_is_retryable_quota_errors_not_retryable():
    """配额/预算拒绝=确定性语义，未知保守重试的白烧放大在配额面=S155 同族。"""
    from ironman.errors import BudgetExceededError
    from nexus.credits import CreditsInsufficientError
    from nexus.llm_utils import is_retryable_error

    assert is_retryable_error(CreditsInsufficientError("余额不足")) is False
    assert is_retryable_error(BudgetExceededError("daily cap")) is False


# ---------------------------------------------------------------------------
# LLMCore 主链同律（本地失败不喂熔断 + 中性取消归还配额）
# ---------------------------------------------------------------------------


def _core_service():
    from nexus.llm_core import LLMCore

    return object.__new__(LLMCore)


@pytest.mark.asyncio
async def test_llm_core_local_failure_releases_probe_quota(monkeypatch):
    import contextlib

    import nexus.circuit_breaker as cb
    import nexus.llm_core as core
    from nexus.credits import CreditsInsufficientError

    fake = _FakeCircuit()
    recorded: list[object] = []

    async def _fake_record(key, error, response=None):  # noqa: ANN001
        recorded.append(error)

    @contextlib.asynccontextmanager
    async def _fake_telemetry(*args, **kwargs):  # noqa: ANN002,ANN003
        yield SimpleNamespace(), 0.0

    async def _do():
        raise CreditsInsufficientError("余额不足")

    monkeypatch.setattr(core, "get_llm_circuit", lambda key: fake)
    monkeypatch.setattr(cb, "record_llm_outcome", _fake_record)
    monkeypatch.setattr(core, "llm_telemetry", _fake_telemetry)
    monkeypatch.setattr(core, "effective_retries", lambda n: n)

    with pytest.raises(CreditsInsufficientError):
        await _core_service()._execute(
            _do, timeout=5.0, max_retries=1, app_name="t", request_id="-", kind="chat",
        )

    assert "acquire" in fake.calls
    assert "release_neutral" in fake.calls, f"本地失败须归还探测配额，实得 {fake.calls}"
    assert recorded == [], f"本地失败不得喂熔断，实得 {recorded}"


@pytest.mark.asyncio
async def test_llm_core_cancelled_neutral_returns_quota(monkeypatch):
    import asyncio
    import contextlib

    import nexus.circuit_breaker as cb
    import nexus.llm_core as core

    fake = _FakeCircuit()
    recorded: list[object] = []

    async def _fake_record(key, error, response=None):  # noqa: ANN001
        recorded.append(error)

    @contextlib.asynccontextmanager
    async def _fake_telemetry(*args, **kwargs):  # noqa: ANN002,ANN003
        yield SimpleNamespace(), 0.0

    async def _do():
        raise asyncio.CancelledError()

    monkeypatch.setattr(core, "get_llm_circuit", lambda key: fake)
    monkeypatch.setattr(cb, "record_llm_outcome", _fake_record)
    monkeypatch.setattr(core, "llm_telemetry", _fake_telemetry)
    monkeypatch.setattr(core, "effective_retries", lambda n: n)

    with pytest.raises(asyncio.CancelledError):
        await _core_service()._execute(
            _do, timeout=5.0, max_retries=1, app_name="t", request_id="-", kind="chat",
        )

    assert "release_neutral" in fake.calls, f"裸取消须中性归还探测配额，实得 {fake.calls}"
    assert recorded == []
