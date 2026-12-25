from __future__ import annotations

import asyncio

import pytest

import nexus.discovery as discovery
from nexus.lion import _resolve_chat_gateway_base


def _run(coro: object) -> dict[str, object]:
    return asyncio.run(coro)  # type: ignore[arg-type]


def _stub_discovery(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    async def _fake(name: str, prefer: str = "internal") -> str:
        assert name == "promptmanager"
        return value

    monkeypatch.setattr(discovery, "resolve_service", _fake)


def test_discovery_preferred_over_static(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_discovery(monkeypatch, "http://10.100.0.1:8021")
    cfg = {"base_url": "http://dead:8400", "api_key": "gw-x", "model": "deepseek-flash"}
    out = _run(_resolve_chat_gateway_base(cfg))
    assert out["base_url"] == "http://10.100.0.1:8021/api/gateway/v1"
    assert out["api_key"] == "gw-x"
    assert out["model"] == "deepseek-flash"
    assert cfg["base_url"] == "http://dead:8400"


def test_falls_back_to_env_when_discovery_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_discovery(monkeypatch, "")
    monkeypatch.setenv("PM_GATEWAY_URL", "http://gw/api/gateway/v1")
    out = _run(_resolve_chat_gateway_base({"base_url": "http://dead:8400"}))
    assert out["base_url"] == "http://gw/api/gateway/v1"


def test_keeps_lion_when_all_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_discovery(monkeypatch, "")
    monkeypatch.delenv("PM_GATEWAY_URL", raising=False)
    cfg = {"base_url": "http://lion:8400"}
    assert _run(_resolve_chat_gateway_base(cfg)) == cfg


def test_empty_config_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_discovery(monkeypatch, "http://x:1")
    assert _run(_resolve_chat_gateway_base({})) == {}
