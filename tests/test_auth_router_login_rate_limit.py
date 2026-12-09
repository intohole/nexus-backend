"""create_auth_router login 限流 opt-in 测试：默认关/开启后 429+Retry-After/空串灰度放行。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus.auth_routes import create_auth_router


class _StubSDK:
    async def login(self, **kwargs) -> dict:
        return {"success": True, "data": {"access_token": "t", "refresh_token": "r"}}


def _build_app(**kwargs) -> FastAPI:
    app = FastAPI()
    app.include_router(
        create_auth_router(prefix="/uc-auth", uc_sdk_provider=lambda: _StubSDK(), **kwargs)
    )
    return app


def _login(app: FastAPI):
    return TestClient(app).post("/uc-auth/login", json={"username": "u", "password": "p"})


def test_login_rate_limit_default_off() -> None:
    app = _build_app()
    for _ in range(5):
        assert _login(app).status_code == 200


def test_login_rate_limit_opt_in_returns_429_after_threshold() -> None:
    app = _build_app(login_rate_limit=lambda: "2/minute")
    assert _login(app).status_code == 200
    assert _login(app).status_code == 200
    third = _login(app)
    assert third.status_code == 429
    assert third.headers.get("Retry-After") is not None


def test_login_rate_limit_empty_string_is_runtime_gray_release() -> None:
    app = _build_app(login_rate_limit=lambda: "")
    for _ in range(5):
        assert _login(app).status_code == 200
