"""r312 web_search 薄门面守底：契约面（search/search_with_context/Spider 包装/单例/
凭证单飞/recency 降级/错误降级）。网关交互为单测边界桩，真链验收走部署后生产探针。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nexus.web_search import (
    SpiderSearchResponse,
    SpiderSearchResult,
    WebSearchService,
    get_web_search_service,
)


class _FakeResp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {
            "search_result": [
                {"title": "标题A", "content": "内容A", "link": "https://a.com/1",
                 "media": "站点A", "icon": "", "refer": "", "publish_date": "2026-12-01"},
                {"title": "标题B", "content": "内容B", "link": "https://b.com/2",
                 "media": "站点B", "icon": "", "refer": "", "publish_date": None},
            ],
            "search_intent": [],
            "id": "req-1",
        }
        self.text = str(self._payload)[:200]

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _reset_singleton():
    WebSearchService._instance = None
    WebSearchService._credentials = None
    WebSearchService._credentials_lock = None
    import nexus.web_search as ws
    ws._web_search_service = None
    yield
    WebSearchService._instance = None
    WebSearchService._credentials = None
    WebSearchService._credentials_lock = None
    ws._web_search_service = None


def test_singleton_identity():
    assert get_web_search_service() is get_web_search_service()


def test_empty_query_short_circuits():
    svc = get_web_search_service()
    assert asyncio.run(svc.search("")) == []
    assert asyncio.run(svc.search("   ")) == []


def test_unresolved_credentials_degrades_empty():
    svc = get_web_search_service()

    async def fake_cfg():
        return {"gateway_url": "", "base_url": "", "api_key": ""}

    with patch("nexus.web_search.get_promptmanager_config", fake_cfg):
        assert asyncio.run(svc.search("查询")) == []


def test_search_posts_unified_payload_and_normalizes():
    captured = {}

    async def fake_post(self, url, json=None, headers=None, **kwargs):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return _FakeResp()

    svc = get_web_search_service()
    svc._credentials = ("http://pm:8400/api/gateway/v1", "gw-test-key")

    async def run():
        with patch("httpx.AsyncClient.post", new=fake_post):
            return await svc.search("测试查询", count=8, recency="oneWeek")

    results = asyncio.run(run())
    assert captured["url"] == "http://pm:8400/api/gateway/v1/web_search"
    assert captured["json"]["search_query"] == "测试查询"
    assert captured["json"]["count"] == 8
    assert captured["json"]["search_recency_filter"] == "oneWeek"
    assert captured["headers"]["Authorization"] == "Bearer gw-test-key"
    assert len(results) == 2
    assert results[0]["title"] == "标题A"


def test_recency_long_window_falls_back():
    captured = {}

    async def fake_post(self, url, json=None, headers=None, **kwargs):
        captured["json"] = json
        return _FakeResp()

    svc = get_web_search_service()
    svc._credentials = ("http://pm:8400/api/gateway/v1", "gw-test-key")

    async def run():
        with patch("httpx.AsyncClient.post", new=fake_post):
            return await svc.search("查询", recency="threeYears")

    asyncio.run(run())
    assert captured["json"]["search_recency_filter"] == "oneYear"


def test_gateway_error_degrades_empty():
    svc = get_web_search_service()
    svc._credentials = ("http://pm:8400/api/gateway/v1", "gw-test-key")

    async def fake_post(self, url, json=None, headers=None, **kwargs):
        return _FakeResp(payload={"error": {"message": "boom"}, "status": 502})

    async def run():
        with patch("httpx.AsyncClient.post", new=fake_post):
            return await svc.search("查询")

    assert asyncio.run(run()) == []


def test_search_with_context_format():
    svc = get_web_search_service()
    svc._credentials = ("http://pm:8400/api/gateway/v1", "gw-test-key")

    async def fake_post(self, url, json=None, headers=None, **kwargs):
        return _FakeResp()

    async def run():
        with patch("httpx.AsyncClient.post", new=fake_post):
            return await svc.search_with_context("查询", max_chars=4)

    ctx = asyncio.run(run())
    assert "1. 标题A (站点A)" in ctx
    assert "内容A"[:4] in ctx
    assert "来源: https://a.com/1" in ctx


def test_spider_wrappers():
    r = SpiderSearchResult({"title": "t", "link": "l", "content": "c"})
    assert r.title == "t" and r.link == "l"
    resp = SpiderSearchResponse("q", results=[r])
    assert resp.success and len(resp.results) == 1
    empty = SpiderSearchResponse("q", error="x")
    assert not empty.success


@pytest.mark.asyncio
async def test_credentials_singleflight(monkeypatch):
    import nexus.web_search as ws

    resolved = {"n": 0}

    async def fake_cfg():
        resolved["n"] += 1
        await asyncio.sleep(0.05)
        return {"gateway_url": "http://pm:8400/api/gateway/v1", "api_key": "gw-k"}

    monkeypatch.setattr(ws, "get_promptmanager_config", fake_cfg)
    svc = get_web_search_service()
    results = await asyncio.gather(*[svc._ensure_credentials() for _ in range(4)])
    assert resolved["n"] == 1
    assert all(c == ("http://pm:8400/api/gateway/v1", "gw-k") for c in results)
