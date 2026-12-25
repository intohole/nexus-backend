from __future__ import annotations

import pytest

from nexus.lion import _apply_dynamic_gateway


def test_dynamic_gateway_overrides_chat_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PM_GATEWAY_URL", "http://10.100.0.1/prompt-manager/api/gateway/v1")
    cfg = {"base_url": "http://dead:8400", "api_key": "gw-x", "model": "deepseek-flash"}
    out = _apply_dynamic_gateway("chat", cfg)
    assert out["base_url"] == "http://10.100.0.1/prompt-manager/api/gateway/v1"
    assert out["api_key"] == "gw-x"
    assert out["model"] == "deepseek-flash"
    assert cfg["base_url"] == "http://dead:8400"


def test_dynamic_gateway_falls_back_when_env_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PM_GATEWAY_URL", raising=False)
    cfg = {"base_url": "http://x:8400"}
    assert _apply_dynamic_gateway("chat", cfg) == cfg


def test_dynamic_gateway_ignores_non_chat_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PM_GATEWAY_URL", "http://gw/api/gateway/v1")
    cfg = {"base_url": "http://embed:9000"}
    assert _apply_dynamic_gateway("embed", cfg) == cfg


def test_dynamic_gateway_ignores_placeholder_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PM_GATEWAY_URL", "${PM_GATEWAY_URL}")
    cfg = {"base_url": "http://x:8400"}
    assert _apply_dynamic_gateway("chat", cfg) == cfg
