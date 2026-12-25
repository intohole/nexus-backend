"""r312 browser 薄门面守底：三活端点契约（snapshot/aria/extract）+429 结构化退避面+
BrowserHubError 三字段。传输层为单测边界桩，真链验收走部署后生产探针。"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nexus.browser import (
    BrowserHubClient,
    BrowserHubError,
    extract,
    get_browser_client,
    get_browserhub_base_url,
    render,
    snapshot,
)


def _client_with_transport(handler) -> BrowserHubClient:
    return BrowserHubClient(base_url="http://hub:8330", transport=httpx.MockTransport(handler))


def test_client_identity():
    assert get_browser_client() is get_browser_client()


def test_env_base_url_priority(monkeypatch):
    monkeypatch.setenv("BROWSERHUB_BASE_URL", "http://env-hub:8330/")
    assert get_browserhub_base_url() == "http://env-hub:8330"


def test_discovery_overrides_env(monkeypatch):
    import nexus.browser as browser_mod
    monkeypatch.setenv("BROWSERHUB_BASE_URL", "http://env-old:8330")
    monkeypatch.setattr(browser_mod, "resolve_cached",
                        lambda name: "http://live-hub:8033" if name == "browserhub" else "")
    assert get_browserhub_base_url() == "http://live-hub:8033"


def test_snapshot_posts_expected_payload():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["json"] = request.read()
        return httpx.Response(200, json={"asset_rel": "assets/x.png"})

    resp = asyncio_run(_client_with_transport(handler).snapshot(
        "https://example.com", allow_private=False, storage_state={"cookies": []}))
    assert captured["path"] == "/api/browser/v1/snapshot"
    assert b'"allow_private":false' in captured["json"].replace(b" ", b"")
    assert resp["asset_rel"] == "assets/x.png"


def test_extract_passes_wait_selector_and_format():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = request.read()
        return httpx.Response(200, json={"html": "<div>x</div>"})

    resp = asyncio_run(_client_with_transport(handler).extract(
        "https://example.com", fmt="html", wait_selector=".main", allow_private=False))
    body = captured["json"]
    assert b'"format":"html"' in body.replace(b" ", b"")
    assert b'"wait_selector":".main"' in body.replace(b" ", b"")
    assert resp["html"] == "<div>x</div>"


def test_busy_429_carries_structured_backoff():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"detail": {"retry_after_ms": 1500, "queue_depth": 3}})

    client = _client_with_transport(handler)
    with pytest.raises(BrowserHubError) as exc:
        asyncio_run(client.extract("https://example.com"))
    assert exc.value.status_code == 429
    assert exc.value.retry_after_ms == 1500
    assert exc.value.queue_depth == 3


def test_http_error_wraps_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = _client_with_transport(handler)
    with pytest.raises(BrowserHubError) as exc:
        asyncio_run(client.snapshot("https://example.com"))
    assert exc.value.status_code is None
    assert "不可达" in str(exc.value)


def test_module_level_aliases():
    assert callable(snapshot)
    assert callable(extract)
    assert callable(render)
    assert "snapshot" in __import__("nexus.browser", fromlist=["__all__"]).__all__
    assert "render" in __import__("nexus.browser", fromlist=["__all__"]).__all__


def test_render_posts_expected_payload():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["json"] = request.read()
        return httpx.Response(200, json={"png": "aGk=", "mime": "image/png"})

    html = '<!DOCTYPE html><html><body style="margin:0"><img id="s"></body></html>'
    resp = asyncio_run(_client_with_transport(handler).render(
        html, viewport={"width": 512, "height": 512},
        shot_selector="#s", settle_ms=120, omit_background=True))
    assert captured["path"] == "/api/browser/v1/render"
    body = captured["json"].replace(b" ", b"")
    assert b'"html":"' in body
    assert b'"viewport":{"width":512,"height":512}' in body
    assert b'"shot_selector":"#s"' in body
    assert b'"settle_ms":120' in body
    assert b'"omit_background":true' in body
    assert resp["png"] == "aGk="


def test_render_omits_unset_optionals():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = request.read()
        return httpx.Response(200, json={"png": "aGk="})

    asyncio_run(_client_with_transport(handler).render(
        "<html><body>x</body></html>", settle_ms=300))
    body = captured["json"].replace(b" ", b"")
    assert b"viewport" not in body
    assert b"shot_selector" not in body
    assert b"omit_background" not in body
    assert b'"settle_ms":300' in body


def test_session_open_act_close_dispatch():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.read()))
        if request.method == "DELETE":
            return httpx.Response(200, json={"closed": True})
        return httpx.Response(200, json={"session_id": "s1", "ok": True})

    client = _client_with_transport(handler)
    opened = asyncio_run(client.open_session(
        {"url": "https://x.com", "viewport": {"width": 800, "height": 600}}))
    asyncio_run(client.act("s1", {"action": "screenshot", "selector": "canvas", "return_bytes": True}))
    asyncio_run(client.close_session("s1"))
    assert opened["session_id"] == "s1"
    assert seen[0][:2] == ("POST", "/api/browser/v1/sessions")
    assert b'"url":"https://x.com"' in seen[0][2].replace(b" ", b"")
    assert seen[1][:2] == ("POST", "/api/browser/v1/sessions/s1/act")
    assert b'"selector":"canvas"' in seen[1][2].replace(b" ", b"")
    assert seen[2][:2] == ("DELETE", "/api/browser/v1/sessions/s1")


def test_session_module_aliases_exported():
    import nexus.browser as nb

    assert callable(nb.open_session) and callable(nb.act) and callable(nb.close_session)
    assert {"open_session", "act", "close_session"} <= set(nb.__all__)


def test_ready_and_pool_stats_dispatch():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"ok": True})

    client = _client_with_transport(handler)
    asyncio_run(client.ready())
    asyncio_run(client.pool_stats())
    assert seen[0][:2] == ("GET", "/ready")
    assert seen[1][:2] == ("GET", "/api/_internal/pool")


def test_ready_pool_module_aliases():
    import nexus.browser as nb

    assert callable(nb.ready) and callable(nb.pool_stats)
    assert {"ready", "pool_stats"} <= set(nb.__all__)


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)
