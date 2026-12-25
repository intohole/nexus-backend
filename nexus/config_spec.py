"""业务配置类型化原语：字段即默认值，Lion 远程值覆盖，TTL + last-good。"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, ClassVar, TypeVar

from pydantic import BaseModel, ConfigDict

from nexus.lion import get_business_config

_DEFAULT_TTL: float = 60.0
_SECRET_MARKERS: tuple[str, ...] = (
    "secret", "api_key", "app_key", "token", "password", "private_key",
)

T = TypeVar("T", bound="BusinessConfig")
_STATE: dict[type["BusinessConfig"], tuple[float, "BusinessConfig"]] = {}
_LOCKS: dict[type["BusinessConfig"], asyncio.Lock] = {}


class BusinessConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    lion_key: ClassVar[str] = ""
    group_name: ClassVar[str] = "business"
    owner: ClassVar[str] = ""
    description: ClassVar[str] = ""
    secret_fields: ClassVar[tuple[str, ...]] = ()
    value_type: ClassVar[str] = "object"
    ttl_seconds: ClassVar[float] = _DEFAULT_TTL

    @classmethod
    def _is_secret(cls) -> bool:
        if cls.secret_fields:
            return True
        lowered = cls.lion_key.lower()
        return any(marker in lowered for marker in _SECRET_MARKERS)

    @classmethod
    def current(cls: type[T]) -> T:
        state = _STATE.get(cls)
        if state is not None:
            return state[1]  # type: ignore[return-value]
        return cls()

    @classmethod
    async def load(cls: type[T], force: bool = False) -> T:
        state = _STATE.get(cls)
        if not force and state is not None and time.monotonic() - state[0] < cls.ttl_seconds:
            return state[1]  # type: ignore[return-value]
        lock = _LOCKS.setdefault(cls, asyncio.Lock())
        async with lock:
            state = _STATE.get(cls)
            if not force and state is not None and time.monotonic() - state[0] < cls.ttl_seconds:
                return state[1]  # type: ignore[return-value]
            fallback = state[1] if state is not None else cls()
            model = fallback
            try:
                raw = await get_business_config(cls.lion_key)
            except Exception:
                raw = None
            if isinstance(raw, dict) and raw and raw.get("success") is not False:
                data = {
                    k: v for k, v in raw.items()
                    if k not in ("success", "detail")
                }
                try:
                    model = cls.model_validate(data)
                except Exception:
                    model = fallback
            _STATE[cls] = (time.monotonic(), model)
            return model  # type: ignore[return-value]

    @classmethod
    def declaration(cls) -> dict[str, Any]:
        default_value = json.dumps(cls().model_dump(), ensure_ascii=False)
        return {
            "group_name": cls.group_name,
            "key": cls.lion_key,
            "value_type": cls.value_type or "object",
            "schema_def": "",
            "default_value": default_value,
            "description": cls.description,
            "owner": cls.owner,
            "secret": cls._is_secret(),
            "declared_by": "sdk",
        }


def register_business_configs(*classes: type[BusinessConfig]) -> list[dict[str, Any]]:
    return [cls.declaration() for cls in classes]


def reset_business_config_state() -> None:
    _STATE.clear()
    _LOCKS.clear()
