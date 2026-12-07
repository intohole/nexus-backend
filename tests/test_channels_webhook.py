"""WebhookChannel/deliver_webhook 原语守底（r298）：
默认行为向后兼容（成功阈值 <300、payload 形态逐字）+ headers/success_threshold
参数面（moutain 换核消费实锚：阈值 <400、自配 headers）。"""
import json

import httpx
import pytest

from nexus.channels.webhook import WebhookChannel, deliver_webhook


def _patch_transport(monkeypatch, handler):
    real_init = httpx.AsyncClient.__init__

    def patched_init(client, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        real_init(client, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", patched_init)


@pytest.mark.asyncio
async def test_deliver_webhook_success_below_default_threshold(monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"ok": True})

    _patch_transport(monkeypatch, handler)
    ok = await deliver_webhook("http://gw.example/hooks", {"a": 1, "b": "x"})
    assert ok is True
    assert seen["url"] == "http://gw.example/hooks"
    assert seen["payload"] == {"a": 1, "b": "x"}


@pytest.mark.asyncio
async def test_deliver_webhook_default_threshold_rejects_3xx(monkeypatch):
    _patch_transport(monkeypatch, lambda request: httpx.Response(302))
    ok = await deliver_webhook("http://gw.example/hooks", {"a": 1})
    assert ok is False


@pytest.mark.asyncio
async def test_deliver_webhook_custom_threshold_4xx(monkeypatch):
    _patch_transport(monkeypatch, lambda request: httpx.Response(399))
    ok = await deliver_webhook(
        "http://gw.example/hooks", {"a": 1}, success_threshold=400
    )
    assert ok is True


@pytest.mark.asyncio
async def test_deliver_webhook_passes_headers(monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["token"] = request.headers.get("x-token")
        return httpx.Response(200)

    _patch_transport(monkeypatch, handler)
    ok = await deliver_webhook(
        "http://gw.example/hooks", {"a": 1}, headers={"X-Token": "abc"}
    )
    assert ok is True
    assert seen["token"] == "abc"


@pytest.mark.asyncio
async def test_deliver_webhook_exception_returns_false(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    _patch_transport(monkeypatch, handler)
    ok = await deliver_webhook("http://gw.example/hooks", {"a": 1})
    assert ok is False


@pytest.mark.asyncio
async def test_webhook_channel_send_backward_compatible(monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(201)

    _patch_transport(monkeypatch, handler)
    channel = WebhookChannel()
    ok = await channel.send(
        {
            "webhook_url": "http://gw.example/hooks",
            "title": "t",
            "content": "c",
            "type": "system",
            "priority": 2,
            "data": {"k": "v"},
            "created_at": "2026-12-07T00:00:00",
        }
    )
    assert ok is True
    assert seen["payload"] == {
        "title": "t",
        "content": "c",
        "type": "system",
        "priority": 2,
        "data": {"k": "v"},
        "timestamp": "2026-12-07T00:00:00",
    }


@pytest.mark.asyncio
async def test_webhook_channel_missing_url_skips(monkeypatch):
    channel = WebhookChannel()
    ok = await channel.send({"title": "t"})
    assert ok is False
