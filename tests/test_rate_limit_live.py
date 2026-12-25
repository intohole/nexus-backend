"""平台限流中间件 Lion 动态覆盖契约测试（默认关，键存在才生效）。"""
from __future__ import annotations

import pytest

import nexus.rate_limit.middleware as mw


def _dummy_app(scope, receive, send):
    return None


@pytest.fixture(autouse=True)
def _reset() -> None:
    mw.reset_live_override()
    yield
    mw.reset_live_override()


@pytest.mark.asyncio
async def test_refresh_sets_override(monkeypatch) -> None:
    async def fake(key: str) -> dict:
        return {"requests_per_minute": 10, "requests_per_hour": 100}

    monkeypatch.setattr("nexus.lion.get_business_config", fake)
    await mw._refresh_live_limits()
    assert mw._LIVE_OVERRIDE == {"rpm": 10, "rph": 100}


@pytest.mark.asyncio
async def test_refresh_ignores_empty_and_failure(monkeypatch) -> None:
    async def empty(key: str) -> dict:
        return {}

    monkeypatch.setattr("nexus.lion.get_business_config", empty)
    await mw._refresh_live_limits()
    assert mw._LIVE_OVERRIDE == {}

    async def fail(key: str) -> dict:
        return {"success": False, "detail": "x"}

    monkeypatch.setattr("nexus.lion.get_business_config", fail)
    await mw._refresh_live_limits()
    assert mw._LIVE_OVERRIDE == {}


@pytest.mark.asyncio
async def test_refresh_swallows_exception(monkeypatch) -> None:
    async def boom(key: str) -> dict:
        raise RuntimeError("lion down")

    monkeypatch.setattr("nexus.lion.get_business_config", boom)
    await mw._refresh_live_limits()
    assert mw._LIVE_OVERRIDE == {}


def test_effective_limits_override_and_rule_precedence() -> None:
    inst = mw.RateLimitMiddleware(_dummy_app, requests_per_minute=50, requests_per_hour=500)
    assert inst._effective_limits(None) == (50, 500)

    mw._LIVE_OVERRIDE.update({"rpm": 10, "rph": 100})
    assert inst._effective_limits(None) == (10, 100)

    rule = mw.PathRule("/api", 7, 70)
    assert inst._effective_limits(rule) == (7, 70)


def test_live_enabled_flag(monkeypatch) -> None:
    monkeypatch.delenv("NEXUS_HTTP_RATE_LIMIT_LIVE", raising=False)
    assert mw._live_enabled() is False
    monkeypatch.setenv("NEXUS_HTTP_RATE_LIMIT_LIVE", "1")
    assert mw._live_enabled() is True


@pytest.mark.asyncio
async def test_hour_window_uses_effective_rule_limit() -> None:
    inst = mw.RateLimitMiddleware(
        _dummy_app, requests_per_minute=1000, requests_per_hour=0,
        route_rules=[mw.PathRule("/api", 1000, 3)],
    )
    for _ in range(3):
        assert await inst._hour_bucket("/api", "c1", 3).is_allowed() is True
    assert await inst._hour_bucket("/api", "c1", 3).is_allowed() is False


@pytest.mark.asyncio
async def test_hour_window_rebuilds_on_limit_change() -> None:
    inst = mw.RateLimitMiddleware(_dummy_app, requests_per_minute=1000, requests_per_hour=5)
    window = inst._hour_bucket("", "c", 5)
    for _ in range(5):
        assert await window.is_allowed() is True
    assert await inst._hour_bucket("", "c", 5).is_allowed() is False
    assert await inst._hour_bucket("", "c", 10).is_allowed() is True
