"""r311 llm_policy 策略组合原语守底：五段编排序+per-call 覆盖+asyncgen 入口。"""
import pytest

pytestmark = pytest.mark.anyio

from nexus.llm_policy import LLMCallPolicy, guarded_stream, llm_guard


class _World:
    def __init__(self):
        self.limited_calls: list[dict] = []
        self.guard_calls: list[dict] = []
        self.budget_allowed = True

    def limiter(self):
        world = self

        class _L:
            def limited(self, caller="", background=False):
                world.limited_calls.append({"caller": caller, "background": background})

                class _CM:
                    async def __aenter__(self):
                        return self

                    async def __aexit__(self, *exc):
                        return False

                return _CM()

        return _L()

    def guard(self):
        world = self

        class _G:
            async def call_with_guard(self, fn, estimated_tokens=0, operation=""):
                world.guard_calls.append({"estimated_tokens": estimated_tokens, "operation": operation})
                return await fn()

            async def check_budget(self, estimated_tokens=0):
                return {"allowed": world.budget_allowed, "reason": "test"}

        return _G()


@pytest.fixture
def world(monkeypatch):
    w = _World()
    monkeypatch.setattr("nexus.llm_policy.get_llm_rate_limiter", lambda: w.limiter())
    monkeypatch.setattr("nexus.llm_policy.get_cost_guard", lambda: w.guard())
    return w


def _policy(**kw) -> LLMCallPolicy:
    return LLMCallPolicy(**kw)


async def test_guard_happy_path_calls_limit_then_budget(world, monkeypatch) -> None:
    order: list[str] = []

    async def _init():
        order.append("init")
        return True

    policy = _policy(init=_init, caller="op")

    @llm_guard(policy, {"ok": False})
    async def fn():
        order.append("call")
        return {"ok": True}

    assert await fn() == {"ok": True}
    assert order == ["init", "call"]
    assert world.limited_calls == [{"caller": "op", "background": False}]
    assert world.guard_calls == [{"estimated_tokens": 2000, "operation": "op"}]


async def test_init_fail_short_circuit_returns_fallback(world) -> None:
    called = []

    async def _init():
        return False

    policy = _policy(init=_init)

    @llm_guard(policy, lambda: {"fb": True})
    async def fn():
        called.append(1)
        return {}

    assert await fn() == {"fb": True}
    assert called == []
    assert world.limited_calls == []


async def test_fake_llm_short_circuits_before_init(world) -> None:
    order = []

    async def _init():
        order.append("init")
        return True

    policy = _policy(
        init=_init,
        fake_enabled=lambda: True,
        fake_llm=lambda name, args, kwargs, fb: {"fake": name, "fallback_was_callable": callable(fb)},
    )

    @llm_guard(policy, lambda: {"fb": True})
    async def fn():
        order.append("call")
        return {}

    assert await fn() == {"fake": "fn", "fallback_was_callable": True}
    assert order == []


async def test_require_configured_policy_and_percall_override(world) -> None:
    configured = {"ok": False}
    policy = _policy(
        init=lambda: _true(),
        is_configured=lambda: configured["ok"],
        require_configured=True,
    )

    async def _true():
        return True

    @llm_guard(policy, "fb")
    async def fn():
        return "ok"

    assert await fn() == "fb"
    configured["ok"] = True
    assert await fn() == "ok"

    @llm_guard(policy, "fb2", require_configured=False)
    async def fn2():
        return "ok2"

    configured["ok"] = False
    assert await fn2() == "ok2"


async def test_error_fallback_with_classifier_and_hook(world) -> None:
    def _classify(e):
        return "network" if "timeout" in str(e) else "other"

    def _hook(result, kind):
        if isinstance(result, dict):
            result.setdefault("_llm_error_kind", kind)
        return result

    policy = _policy(error_classifier=_classify, error_hook=_hook)

    @llm_guard(policy, lambda: {"v": ""})
    async def fn():
        raise RuntimeError("connection timeout")

    out = await fn()
    assert out == {"v": "", "_llm_error_kind": "network"}
    assert world.guard_calls, "异常发生在限流+预算段内"


async def test_percall_background_override(world) -> None:
    policy = _policy(background=False)

    @llm_guard(policy, "fb", background=True)
    async def fn():
        return "ok"

    await fn()
    assert world.limited_calls == [{"caller": "fn", "background": True}]


async def test_guarded_stream_budget_blocked_yields_fallback(world) -> None:
    world.budget_allowed = False
    policy = _policy(caller="stream_op")

    async def gen():
        yield "a"

    chunks = [c async for c in guarded_stream(policy, gen, "fallback-text")]
    assert chunks == ["fallback-text"]
    assert world.limited_calls == []


async def test_guarded_stream_happy_path_and_exception(world) -> None:
    policy = _policy()

    async def gen():
        yield "a"
        yield "b"

    chunks = [c async for c in guarded_stream(policy, gen, "fb")]
    assert chunks == ["a", "b"]

    async def bad_gen():
        yield "x"
        raise RuntimeError("boom")

    chunks2 = [c async for c in guarded_stream(policy, bad_gen, "fb2")]
    assert chunks2 == ["x", "fb2"]
