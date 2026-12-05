"""r170 刀1a 守底：streaming_gateway_executor 流式能力面（R161-1 铁律消费侧直兑）。

- gateway_executor 裸函数无 generate_stream=nexus 自身 agent 面零漂移（非流式维持）
- streaming 变体暴露 generate_stream=流式在役仓接线不杀流式
- 语义四面对称：熔断预检短路零请求/provider 失败记熔断/中性退出归还配额/credits 插桩命中
"""
from __future__ import annotations

import asyncio

import pytest

import nexus.harness_llm as hl


class FakeCircuit:
    def __init__(self, calls: list[str], fail_acquire: bool = False):
        self._calls = calls
        self._fail_acquire = fail_acquire

    async def acquire_call(self):
        if self._fail_acquire:
            from nexus.circuit_breaker import CircuitBreakerOpenError

            raise CircuitBreakerOpenError("circuit OPEN")
        self._calls.append("acquire")

    async def release_neutral(self):
        self._calls.append("release_neutral")


def _patch_common(monkeypatch, calls: list[str], fail_acquire: bool = False):
    def fake_route(app):
        return None

    monkeypatch.setattr(hl, "ensure_gateway_route", lambda app: fake_route(app))
    import nexus.circuit_breaker as cb

    monkeypatch.setattr(cb, "get_llm_circuit", lambda key: FakeCircuit(calls, fail_acquire))
    monkeypatch.setattr(cb, "llm_provider_key", lambda llm: "llm:default")
    recorded: list[tuple] = []

    async def fake_record(key, error, response):
        recorded.append((key, error is not None))

    monkeypatch.setattr(cb, "record_llm_outcome", fake_record)
    return recorded


def test_plain_executor_has_no_generate_stream():
    """零漂移守底：gateway_executor 工厂本身不带流式属性（裸函数返回体亦无）。"""
    assert getattr(hl.gateway_executor, "generate_stream", None) is None


@pytest.mark.asyncio
async def test_streaming_executor_exposes_generate_stream_and_call_delegates(monkeypatch):
    calls: list[str] = []
    _patch_common(monkeypatch, calls)

    async def fake_facade_execute(request, provider=None):
        calls.append("execute")
        return "resp"

    import ironman._facade_core as facade

    monkeypatch.setattr(facade, "_execute", fake_facade_execute)

    executor = hl.streaming_gateway_executor("testapp")
    # __call__ 走 gateway_executor 同款闭包（身份门+熔断+credits 插桩链）
    assert await executor(object()) == "resp"
    assert calls == ["acquire", "execute"]
    # 流式属性在场=base.py getattr 命中流式分支
    assert callable(getattr(executor, "generate_stream", None))


@pytest.mark.asyncio
async def test_generate_stream_yields_chunks_records_success(monkeypatch):
    calls: list[str] = []
    recorded = _patch_common(monkeypatch, calls)
    captured: dict = {}

    async def fake_stream_engine(request, llm_opts, kind):
        captured["stream"] = request.stream
        captured["include_usage"] = request.stream_include_usage
        captured["kind"] = kind
        from ironman.types import StreamChunk

        yield StreamChunk(content="hel", model="m")
        yield StreamChunk(content="lo", model="m")

    import ironman._facade_stream as fs

    monkeypatch.setattr(fs, "_stream_engine", fake_stream_engine)

    from ironman.types import LLMRequest

    executor = hl.streaming_gateway_executor("testapp")
    chunks = [c.content async for c in executor.generate_stream(LLMRequest(messages=[]))]
    assert chunks == ["hel", "lo"]
    # 流式请求强制 stream 标记+引擎 kind 与 base.py 无 executor 分支同形
    assert captured["stream"] is True
    assert captured["include_usage"] is True
    assert captured["kind"] == "agent_stream"
    # 成功记账：回落入口键（StreamChunk 无 provider 归因，r227 单源语义）
    assert recorded == [("llm:default", False)]
    assert calls == ["acquire"]


@pytest.mark.asyncio
async def test_generate_stream_provider_failure_records_circuit_failure(monkeypatch):
    calls: list[str] = []
    recorded = _patch_common(monkeypatch, calls)

    async def failing_stream_engine(request, llm_opts, kind):
        from ironman.types import StreamChunk

        yield StreamChunk(content="par", model="m")
        raise RuntimeError("upstream 500")

    import ironman._facade_stream as fs

    monkeypatch.setattr(fs, "_stream_engine", failing_stream_engine)

    from ironman.types import LLMRequest

    executor = hl.streaming_gateway_executor("testapp")
    with pytest.raises(RuntimeError):
        async for _ in executor.generate_stream(LLMRequest(messages=[])):
            pass
    assert recorded[-1] == ("llm:default", True)
    assert "release_neutral" not in calls


@pytest.mark.asyncio
async def test_generate_stream_local_failure_neutral_no_record(monkeypatch):
    calls: list[str] = []
    recorded = _patch_common(monkeypatch, calls)

    async def local_error_stream_engine(request, llm_opts, kind):
        raise ValueError("local bug")
        yield None  # pragma: no cover  # 含 yield 才是异步生成器

    import ironman._facade_stream as fs

    monkeypatch.setattr(fs, "_stream_engine", local_error_stream_engine)

    from ironman.types import LLMRequest

    executor = hl.streaming_gateway_executor("testapp")
    with pytest.raises(ValueError):
        async for _ in executor.generate_stream(LLMRequest(messages=[])):
            pass
    # local 不连坐+中性归还探测配额（r270/r272 对称面）
    assert recorded == []
    assert calls == ["acquire", "release_neutral"]


@pytest.mark.asyncio
async def test_generate_stream_cancelled_neutral_release(monkeypatch):
    calls: list[str] = []
    recorded = _patch_common(monkeypatch, calls)

    async def cancelled_stream_engine(request, llm_opts, kind):
        raise asyncio.CancelledError()
        yield None  # pragma: no cover

    import ironman._facade_stream as fs

    monkeypatch.setattr(fs, "_stream_engine", cancelled_stream_engine)

    from ironman.types import LLMRequest

    executor = hl.streaming_gateway_executor("testapp")
    with pytest.raises(asyncio.CancelledError):
        async for _ in executor.generate_stream(LLMRequest(messages=[])):
            pass
    assert recorded == []
    assert calls == ["acquire", "release_neutral"]


@pytest.mark.asyncio
async def test_generate_stream_circuit_open_short_circuit_zero_request(monkeypatch):
    calls: list[str] = []
    _patch_common(monkeypatch, calls, fail_acquire=True)
    engine_called: list[bool] = []

    async def fake_stream_engine(request, llm_opts, kind):
        engine_called.append(True)
        yield None  # pragma: no cover

    import ironman._facade_stream as fs

    monkeypatch.setattr(fs, "_stream_engine", fake_stream_engine)

    from ironman.types import LLMRequest

    executor = hl.streaming_gateway_executor("testapp")
    with pytest.raises(Exception):
        async for _ in executor.generate_stream(LLMRequest(messages=[])):
            pass
    # OPEN 短路零请求：引擎从未触达
    assert engine_called == []


@pytest.mark.asyncio
async def test_generate_stream_per_call_identity_gate(monkeypatch):
    """每调用复核：构造后翻转身份门 → generate_stream 拒绝且零引擎触达。"""
    route_calls: list[str] = []

    def counting_route(app):
        route_calls.append(app)

    monkeypatch.setattr(hl, "ensure_gateway_route", lambda app: counting_route(app))
    import nexus.circuit_breaker as cb

    monkeypatch.setattr(cb, "get_llm_circuit", lambda key: FakeCircuit([]))
    monkeypatch.setattr(cb, "llm_provider_key", lambda llm: "llm:default")

    async def fake_stream_engine(request, llm_opts, kind):
        yield None  # pragma: no cover

    import ironman._facade_stream as fs

    monkeypatch.setattr(fs, "_stream_engine", fake_stream_engine)

    from ironman.types import LLMRequest

    executor = hl.streaming_gateway_executor("testapp")
    assert len(route_calls) == 2  # 构造期双复核（外层+gateway_executor 内层）
    monkeypatch.setattr(
        hl,
        "ensure_gateway_route",
        lambda app: (_ for _ in ()).throw(hl.HarnessGatewayError("identity flipped")),
    )
    with pytest.raises(hl.HarnessGatewayError):
        async for _ in executor.generate_stream(LLMRequest(messages=[])):
            pass
    assert len(route_calls) == 2  # 翻转后走抛错路径不再计数（守恒于构造期值）
