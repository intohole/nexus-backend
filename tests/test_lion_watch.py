"""Lion 热更新监听契约测试：SSE 帧解析、缓存失效、按需启停。"""
from __future__ import annotations

import pytest

from nexus.lion import LionIntegration
from nexus.lion_watch import LionWatcher


def test_handle_line_skips_ping_and_non_data() -> None:
    hits: list[int] = []
    watcher = LionWatcher("http://lion:9527", ["default"], "", lambda: hits.append(1))
    watcher.handle_line("")
    watcher.handle_line(": keep-alive comment")
    watcher.handle_line('data: {"ping": true}')
    watcher.handle_line("data: not-json")
    assert hits == []
    watcher.handle_line('data: {"namespace":"default","group_name":"business","key":"uc_auth"}')
    assert hits == [1]


@pytest.mark.asyncio
async def test_invalidate_cache_clears_snapshot_keeps_last_good(monkeypatch) -> None:
    integ = LionIntegration()

    class _Sdk:
        async def get_business_config(self, key: str) -> dict:
            return {"app_key": "k1"}

    monkeypatch.setattr(integ, "_get_lion_sdk", lambda: _Sdk())
    await integ.get_business_config("uc_auth", use_cache=False)
    assert integ._cache and integ._last_good

    integ._invalidate_cache()
    assert integ._cache == {}
    assert integ._cache_ts == {}
    assert "business::uc_auth" in integ._last_good


@pytest.mark.asyncio
async def test_ensure_watch_disabled_when_env_zero(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_LION_WATCH", "0")
    integ = LionIntegration()
    integ._ensure_watch()
    assert integ._watcher is None


@pytest.mark.asyncio
async def test_ensure_watch_starts_when_enabled(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_LION_WATCH", "1")
    captured: dict = {}

    class _FakeWatcher:
        def __init__(self, base_url: str, namespaces: list[str], service_token: str, on_change) -> None:
            captured["base_url"] = base_url
            captured["namespaces"] = namespaces
            captured["on_change"] = on_change
            captured["started"] = False

        def start(self) -> None:
            captured["started"] = True

        async def stop(self) -> None:
            captured["stopped"] = True

    monkeypatch.setattr("nexus.lion.LionWatcher", _FakeWatcher)
    integ = LionIntegration()
    integ._ensure_watch()
    assert isinstance(integ._watcher, _FakeWatcher)
    assert captured["started"] is True
    assert captured["namespaces"] == ["default"]
    assert captured["on_change"] == integ._invalidate_cache


@pytest.mark.asyncio
async def test_ensure_watch_adds_fallback_namespace(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_LION_WATCH", "1")
    from nexus.config.models import LionConfig

    captured: dict = {}

    class _FakeWatcher:
        def __init__(self, base_url: str, namespaces: list[str], service_token: str, on_change) -> None:
            captured["namespaces"] = namespaces

        def start(self) -> None:
            captured["started"] = True

        async def stop(self) -> None:
            pass

    monkeypatch.setattr("nexus.lion.LionWatcher", _FakeWatcher)
    integ = LionIntegration()
    integ._config.lion = LionConfig(namespace="myapp")
    integ._ensure_watch()
    assert captured["namespaces"] == ["myapp", "default"]


@pytest.mark.asyncio
async def test_aclose_stops_watcher(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_LION_WATCH", "1")
    captured: dict = {"stopped": False}

    class _FakeWatcher:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def start(self) -> None:
            pass

        async def stop(self) -> None:
            captured["stopped"] = True

    monkeypatch.setattr("nexus.lion.LionWatcher", _FakeWatcher)
    integ = LionIntegration()
    integ._ensure_watch()
    assert integ._watcher is not None
    await integ.aclose()
    assert captured["stopped"] is True
    assert integ._watcher is None


@pytest.mark.asyncio
async def test_invalidate_clears_business_config_state(monkeypatch) -> None:
    from nexus import config_spec

    calls = {"n": 0}

    def _fake_reset() -> None:
        calls["n"] += 1

    monkeypatch.setattr(config_spec, "reset_business_config_state", _fake_reset)
    LionIntegration()._invalidate_cache()
    assert calls["n"] == 1
