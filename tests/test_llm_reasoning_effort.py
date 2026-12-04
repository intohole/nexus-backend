"""reasoning_effort 透传契约：extra 注入 + 客户端透传，None 时零破坏。"""
import pytest

from nexus.llm import LLMService
from nexus.llm_client import LLMJsonClient


def test_build_extra_injects_effort():
    # r160 走私退役:response_format 移出一等 extra(→LLMOptions.response_format,
    # ironman r160 刀1a wire 同形),extra 只留网关标注键与无一等字段参数。
    extra = LLMService._build_extra(None, "ppt", "high")
    assert extra is not None
    assert extra["reasoning_effort"] == "high"
    assert extra["task_type"] == "ppt"
    assert "response_format" not in extra


def test_build_extra_none_effort_omits_key():
    extra = LLMService._build_extra(False, None, None, None)
    assert extra is None


def test_build_extra_effort_with_namespace():
    extra = LLMService._build_extra("MiaoBi", None, "low")
    assert extra == {"namespace": "MiaoBi", "reasoning_effort": "low"}


@pytest.mark.asyncio
async def test_ask_json_forwards_effort(monkeypatch):
    captured: dict = {}

    async def fake_ask(**kwargs):
        captured.update(kwargs)
        return '{"ok": true}'

    client = LLMJsonClient(model="deepseek-flash", reasoning_effort="high")
    monkeypatch.setattr(client._svc, "_chat", fake_ask)
    result = await client.ask_json(prompt="p", system="s")
    assert result == {"ok": True}
    assert captured.get("reasoning_effort") == "high"


@pytest.mark.asyncio
async def test_ask_json_no_effort_by_default(monkeypatch):
    captured: dict = {}

    async def fake_ask(**kwargs):
        captured.update(kwargs)
        return '{"ok": true}'

    client = LLMJsonClient(model="deepseek-flash")
    monkeypatch.setattr(client._svc, "_chat", fake_ask)
    await client.ask_json(prompt="p", system="s")
    assert "reasoning_effort" not in captured


@pytest.mark.asyncio
async def test_ask_json_call_level_overrides_instance(monkeypatch):
    captured: dict = {}

    async def fake_ask(**kwargs):
        captured.update(kwargs)
        return '{"ok": true}'

    client = LLMJsonClient(model="deepseek-flash", reasoning_effort="high")
    monkeypatch.setattr(client._svc, "_chat", fake_ask)
    await client.ask_json(prompt="p", system="s", reasoning_effort="low")
    assert captured.get("reasoning_effort") == "low"


@pytest.mark.asyncio
async def test_json_mode_first_class_response_format(monkeypatch):
    # r160 走私退役守底:json_mode→LLMOptions.response_format 一等通道,extra 零 response_format。
    import ironman
    import nexus.llm_core as lc

    async def fake_configure(yaml_path=None):
        return None

    async def fake_execute(request, provider_name=None):
        from ironman.types import LLMResponse

        return LLMResponse(content='{"ok": true}', model="m")

    monkeypatch.setattr(lc, "configure_ironman", fake_configure)
    monkeypatch.setattr(ironman, "chat", fake_execute)
    svc = lc.LLMCore()
    opts, *_rest = await svc._prepare_call(
        temperature=None, max_tokens=None, task_type=None, output_mode=None,
        json_mode=True, namespace=None, model=None, enable_thinking=None,
        thinking_budget=None,
    )
    from ironman.types import ResponseFormatJSONObject

    assert isinstance(opts.response_format, ResponseFormatJSONObject)
    assert opts.extra is None or "response_format" not in (opts.extra or {})
