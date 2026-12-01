"""BusinessConfig 类型化原语：默认值/TTL/非法回退/声明结构。"""
from __future__ import annotations

import asyncio

import pytest

from nexus import config_spec


class DemoConfig(config_spec.BusinessConfig):
    lion_key = "demo"
    owner = "tester"
    description = "demo config"
    retries: int = 3
    ratio: float = 0.5
    enabled: bool = True


def test_defaults_when_remote_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    config_spec.reset_business_config_state()

    async def empty(key: str):
        return {}

    monkeypatch.setattr(config_spec, "get_business_config", empty)
    model = asyncio.run(DemoConfig.load(force=True))
    assert model.retries == 3
    assert model.ratio == 0.5
    assert model.enabled is True


def test_remote_values_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    config_spec.reset_business_config_state()

    async def fake(key: str):
        return {"retries": "7", "ratio": 1.25, "enabled": False, "unknown": "x"}

    monkeypatch.setattr(config_spec, "get_business_config", fake)
    model = asyncio.run(DemoConfig.load(force=True))
    assert model.retries == 7
    assert model.ratio == 1.25
    assert model.enabled is False


def test_invalid_values_fall_back(monkeypatch: pytest.MonkeyPatch) -> None:
    config_spec.reset_business_config_state()

    async def broken(key: str):
        return {"retries": "not-a-number"}

    monkeypatch.setattr(config_spec, "get_business_config", broken)
    model = asyncio.run(DemoConfig.load(force=True))
    assert model.retries == 3


def test_ttl_reuses_cached_model(monkeypatch: pytest.MonkeyPatch) -> None:
    config_spec.reset_business_config_state()
    calls: list[str] = []

    async def fake(key: str):
        calls.append(key)
        return {"retries": 9}

    monkeypatch.setattr(config_spec, "get_business_config", fake)
    first = asyncio.run(DemoConfig.load(force=True))
    second = asyncio.run(DemoConfig.load())
    assert first.retries == second.retries == 9
    assert len(calls) == 1


def test_declaration_shape_and_secret() -> None:
    decl = DemoConfig.declaration()
    assert decl["group_name"] == "business"
    assert decl["key"] == "demo"
    assert decl["owner"] == "tester"
    assert decl["value_type"] == "object"
    assert decl["secret"] is False
    assert decl["declared_by"] == "sdk"

    class SecretsConfig(config_spec.BusinessConfig):
        lion_key = "provider_keys"
        secret_fields = ("api_key",)
        api_key: str = ""

    assert SecretsConfig.declaration()["secret"] is True
    assert len(config_spec.register_business_configs(DemoConfig, SecretsConfig)) == 2
