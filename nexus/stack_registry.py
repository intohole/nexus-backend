"""stack 组件注册表机制（r311）：组件名→工厂映射与业务自定义组件注册缝。

内置组件工厂集中在 fastapi_setup（与装配入口同域）；本模块只承载机制，
业务仓经 register_stack_component 注册自定义组件后即可在 stack=[...] 引用。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from fastapi import FastAPI

from nexus.config import NexusConfig

__all__ = ["MountContext", "ComponentFactory", "register_stack_component", "mount_component"]


@dataclass(frozen=True)
class MountContext:
    cfg: NexusConfig
    cors_origins: Optional[list[str]]
    no_cache_prefix: str
    params: dict[str, object]


ComponentFactory = Callable[[FastAPI, MountContext], None]

_COMPONENT_REGISTRY: dict[str, ComponentFactory] = {}


def register_stack_component(name: str, factory: ComponentFactory) -> None:
    """业务自定义 stack 组件注册缝：业务组件可插进 stack 序。

    同名重复注册 fail-fast（内置保留名随首次注册占位，同样禁覆写）；
    factory 签名 (app, MountContext)，ctx.params 为 stack 条目
    ("name", {...}) 携带的组件参数。
    """
    if name in _COMPONENT_REGISTRY:
        raise ValueError(f"stack component {name!r} 已注册（内置保留名或重复注册），禁覆写")
    _COMPONENT_REGISTRY[name] = factory


def register_builtin_factories(factories: dict[str, ComponentFactory]) -> None:
    """内置组件工厂批量注册（fastapi_setup 装配面专用，模块装载期一次性）。

    setdefault 语义：业务若抢在 import fastapi_setup 前注册了同名组件，
    内置装载不静默覆写——与 register_stack_component 的禁覆写承诺同构。
    """
    for name, factory in factories.items():
        _COMPONENT_REGISTRY.setdefault(name, factory)


def mount_component(
    app: FastAPI, name: str, cfg: NexusConfig, cors_origins, no_cache_prefix: str,
    params: Optional[dict[str, object]] = None,
) -> None:
    factory = _COMPONENT_REGISTRY.get(name)
    if factory is None:
        raise ValueError(f"unknown middleware stack component: {name!r}")
    factory(app, MountContext(
        cfg=cfg, cors_origins=cors_origins, no_cache_prefix=no_cache_prefix,
        params=params or {},
    ))
