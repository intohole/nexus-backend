"""r311 stack 注册表化+参数通道+注册缝守底（逐字节等价语义=类序列+kwargs 对照）。"""
import pytest

from nexus.fastapi_setup import (
    LoggingMiddleware,
    LoadingSplashMiddleware,
    RateLimitMiddleware,
    RequestIdMiddleware,
    StaticAssetsCacheMiddleware,
    register_stack_component,
    setup_middleware,
)
from nexus.stack_registry import mount_component
from fastapi import FastAPI


def _build(stack):
    app = FastAPI()
    setup_middleware(app, stack=stack, cors_origins=None, no_cache_prefix="/static")
    return [(m.cls, dict(m.kwargs)) for m in app.user_middleware]


def test_stack_class_sequence_byte_equivalent() -> None:
    built = _build(["logging", "request_id", "no_cache"])
    classes = [cls for cls, _ in built]
    assert classes == [LoggingMiddleware, RequestIdMiddleware, StaticAssetsCacheMiddleware]


def test_stack_reversal_semantics_preserved() -> None:
    outer_to_inner = _build(["logging", "request_id"])
    inner_to_outer = _build(["request_id", "logging"])
    assert [cls for cls, _ in outer_to_inner] == list(reversed([cls for cls, _ in inner_to_outer]))


def test_str_entries_str_form_unchanged_kwargs_empty() -> None:
    built = _build(["request_id"])
    cls, kwargs = built[0]
    assert cls is RequestIdMiddleware
    assert kwargs == {}


def test_tuple_params_channel_rate_limit_kwargs() -> None:
    built = _build([("rate_limit", {"exclude_paths": ["/x"]})])
    cls, kwargs = built[0]
    assert cls is RateLimitMiddleware
    assert kwargs["exclude_paths"] == ["/x"]
    assert "config" in kwargs


def test_tuple_params_override_defaults_no_cache_prefix() -> None:
    built = _build([("no_cache", {"path_prefix": "/assets"})])
    cls, kwargs = built[0]
    assert cls is StaticAssetsCacheMiddleware
    assert kwargs["path_prefix"] == "/assets"


def test_tuple_params_splash_exempt_paths() -> None:
    built = _build([("loading_splash", {"exempt_paths": ["/daily", "/gallery"], "app_name": "X"})])
    cls, kwargs = built[0]
    assert cls is LoadingSplashMiddleware
    assert kwargs["exempt_paths"] == ["/daily", "/gallery"]
    assert kwargs["app_name"] == "X"


def test_mixed_str_and_tuple_entries() -> None:
    built = _build(["request_id", ("no_cache", {"path_prefix": "/a"})])
    assert [cls for cls, _ in built] == [RequestIdMiddleware, StaticAssetsCacheMiddleware]


def test_unknown_component_still_raises() -> None:
    app = FastAPI()
    with pytest.raises(ValueError, match="unknown middleware stack component"):
        setup_middleware(app, stack=["no_such_component"])


def test_register_custom_component_and_mount() -> None:
    calls: list[dict] = []

    def _custom(app, ctx):
        calls.append(dict(ctx.params))

    register_stack_component("custom_probe_r311", _custom)
    try:
        built = _build([("custom_probe_r311", {"k": 1})])
        assert calls == [{"k": 1}]
        assert built == []
    finally:
        from nexus.stack_registry import _COMPONENT_REGISTRY
        _COMPONENT_REGISTRY.pop("custom_probe_r311", None)


def test_register_duplicate_name_rejected() -> None:
    def _factory(app, ctx):
        return None

    with pytest.raises(ValueError, match="已注册"):
        register_stack_component("logging", _factory)


def test_mixed_sequence_merges_flags_paths() -> None:
    app = FastAPI()
    from nexus.stack_registry import MountContext, _COMPONENT_REGISTRY

    seen: list[MountContext] = []

    def _spy(app, ctx):
        seen.append(ctx)

    _COMPONENT_REGISTRY["spy_r311"] = _spy
    try:
        mount_component(app, "spy_r311", None, ["http://x"], "/pfx", {"a": 1})
        assert seen[0].cors_origins == ["http://x"]
        assert seen[0].no_cache_prefix == "/pfx"
        assert seen[0].params == {"a": 1}
    finally:
        _COMPONENT_REGISTRY.pop("spy_r311", None)
