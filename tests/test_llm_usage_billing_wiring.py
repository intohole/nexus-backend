"""extract/embed 按量计费接线守底：LLMService 出口把真实 token usage 交给网关计费。

- extract：ironman extract_with_usage 在役 → charge(kind=extract, usage=tokens+model)；
- embed：ironman embed_with_usage 在役 → charge(kind=embed, usage=input tokens+model)；
- 旧 ironman（无 with_usage 面）→ 优雅回落按次（不 ImportError、不阻断调用）。
"""
import time
import types

import pytest

import nexus.llm_probes as llm_mod
from nexus.llm import LLMService


class _FakeCircuit:
    async def call(self, fn):
        return await fn()

    async def acquire_call(self):
        return None


class _FakeTelemetry:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        class _M:
            def record(self, *args, **kwargs):
                pass
        return (_M(), time.monotonic())

    async def __aexit__(self, *exc):
        return False


def _wire(monkeypatch, fake_ironman):
    charges = []
    preflights = []

    async def noop_async(*args, **kwargs):
        return None

    async def fake_retry(fn, timeout, retries):
        return await fn()

    async def fake_charge(kind, app_name, request_id, model="", usage=None):
        charges.append({"kind": kind, "model": model, "usage": usage})

    async def fake_preflight(kind, model=""):
        preflights.append(kind)

    monkeypatch.setattr(llm_mod, "configure_ironman", noop_async)
    monkeypatch.setattr(llm_mod, "_preflight", fake_preflight)
    monkeypatch.setattr(llm_mod, "_meter", noop_async)
    monkeypatch.setattr(llm_mod, "_charge", fake_charge)
    monkeypatch.setattr(llm_mod, "get_llm_circuit", lambda provider=None: _FakeCircuit())
    monkeypatch.setattr(llm_mod, "llm_telemetry", _FakeTelemetry)
    monkeypatch.setattr(llm_mod, "with_llm_retry", fake_retry)
    monkeypatch.setitem(__import__("sys").modules, "ironman", fake_ironman)
    return charges


def _fake_ironman_with_usage():
    from ironman.types import TokenUsage

    async def extract_with_usage(prompt, schema=None, llm=None, max_retries=2):
        return {"ok": True}, TokenUsage(prompt_tokens=120, completion_tokens=30, total_tokens=150), "deepseek-flash"

    async def embed_with_usage(text, **kwargs):
        return [[0.1, 0.2]], types.SimpleNamespace(prompt_tokens=40, total_tokens=40, model="embedding-3")

    mod = types.ModuleType("ironman")
    mod.extract_with_usage = extract_with_usage
    mod.embed_with_usage = embed_with_usage
    mod.extract = lambda *a, **k: {"ok": True}
    mod.embed = lambda *a, **k: [[0.0]]
    return mod


def _fake_ironman_legacy():
    async def _extract(prompt, schema=None, llm=None, max_retries=2):
        return {"ok": True}

    async def _embed(text, **kwargs):
        return [[0.0]]

    mod = types.ModuleType("ironman")
    mod.extract = _extract
    mod.embed = _embed
    return mod


@pytest.mark.anyio
async def test_extract_charges_with_real_usage(monkeypatch):
    charges = _wire(monkeypatch, _fake_ironman_with_usage())
    out = await LLMService().extract("x")
    assert out == {"ok": True}
    row = [c for c in charges if c["kind"] == "extract"][-1]
    assert row["usage"]["input_tokens"] == 120
    assert row["usage"]["output_tokens"] == 30
    assert row["usage"]["model"] == "deepseek-flash"
    assert row["model"] == "deepseek-flash"


@pytest.mark.anyio
async def test_embed_charges_with_real_usage(monkeypatch):
    charges = _wire(monkeypatch, _fake_ironman_with_usage())
    vectors = await LLMService().embed(["a", "b"])
    assert vectors == [[0.1, 0.2]]
    row = [c for c in charges if c["kind"] == "embed"][-1]
    assert row["usage"]["input_tokens"] == 40
    assert row["usage"]["output_tokens"] == 0
    assert row["usage"]["model"] == "embedding-3"


@pytest.mark.anyio
async def test_extract_legacy_ironman_falls_back_without_usage(monkeypatch):
    charges = _wire(monkeypatch, _fake_ironman_legacy())
    out = await LLMService().extract("x")
    assert out == {"ok": True}
    row = [c for c in charges if c["kind"] == "extract"][-1]
    assert row["usage"] is None
