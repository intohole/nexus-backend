"""KgSDK 契约测试：端点/参数形状、令牌头、错误分类、地址解析链。"""
from __future__ import annotations

import asyncio

import httpx

from nexus.kg_sdk import KgSDK


def _make_sdk(monkeypatch, responses):
    sdk = KgSDK(base_url="http://kg.test:8500", service_token="tok")
    calls: list[tuple] = []

    async def fake_request(method, path, *, json_data=None, data=None, params=None):
        calls.append((method, path, json_data, params))
        key = f"{method} {path}"
        for pattern, result in responses:
            if pattern(key):
                return result
        return {"success": True}

    monkeypatch.setattr(sdk, "_request", fake_request)
    return sdk, calls


def test_entity_context_passes_query_and_limit(monkeypatch):
    sdk, calls = _make_sdk(monkeypatch, [
        (lambda k: k == "GET /api/kg/internal/entity-context", {"found": True, "relations": []}),
    ])
    result = asyncio.run(sdk.entity_context("600519.SH", limit=5))
    assert result == {"found": True, "relations": []}
    method, path, json_data, params = calls[0]
    assert (method, path) == ("GET", "/api/kg/internal/entity-context")
    assert params == {"q": "600519.SH", "limit": 5}
    assert json_data is None


def test_ingest_content_posts_payload(monkeypatch):
    sdk, calls = _make_sdk(monkeypatch, [
        (lambda k: k == "POST /api/kg/ingest-internal", {"success": True, "entities": 3, "relations": 2}),
    ])
    payload = {"title": "贵州茅台回购", "content": "正文", "url": "http://x/1"}
    result = asyncio.run(sdk.ingest_content(payload))
    assert result["entities"] == 3
    method, path, json_data, _ = calls[0]
    assert (method, path) == ("POST", "/api/kg/ingest-internal")
    assert json_data == payload


def test_upsert_company_codes_wraps_companies(monkeypatch):
    sdk, calls = _make_sdk(monkeypatch, [
        (lambda k: k == "POST /api/kg/admin/upsert-company-codes", {"success": True, "matched": 1}),
    ])
    companies = [{"code": "600519.SH", "short_name": "贵州茅台"}]
    result = asyncio.run(sdk.upsert_company_codes(companies))
    assert result["matched"] == 1
    method, path, json_data, _ = calls[0]
    assert (method, path) == ("POST", "/api/kg/admin/upsert-company-codes")
    assert json_data == {"companies": companies}


def test_headers_service_token_explicit_and_env(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "env-token")
    sdk = KgSDK(base_url="http://kg.test:8500", service_token="explicit-token")
    assert asyncio.run(sdk._headers()) == {"X-Service-Token": "explicit-token"}
    sdk_env = KgSDK(base_url="http://kg.test:8500")
    assert asyncio.run(sdk_env._headers()) == {"X-Service-Token": "env-token"}
    monkeypatch.setenv("SERVICE_TOKEN", "")
    sdk_empty = KgSDK(base_url="http://kg.test:8500")
    assert asyncio.run(sdk_empty._headers()) == {}


def test_status_error_classifies_auth():
    sdk = KgSDK(base_url="http://kg.test:8500", service_token="tok")
    req = httpx.Request("GET", "http://kg.test:8500/api/kg/internal/entity-context")
    resp = httpx.Response(401, json={"detail": "服务令牌无效"}, request=req)
    exc = httpx.HTTPStatusError("401", request=req, response=resp)
    err = sdk._status_error(exc)
    assert err["success"] is False and err["status_code"] == 401
    assert sdk._classify_error(err)["error_kind"] == "auth"


def test_classify_error_timeout_and_generic():
    timeout_err = KgSDK._classify_error(
        {"success": False, "detail": "financialKG request timeout at http://kg.test:8500"}
    )
    assert timeout_err["error_kind"] == "timeout"
    generic = KgSDK._classify_error({"success": False, "detail": "Cannot connect to financialKG"})
    assert generic["error_kind"] == "error"
    ok = KgSDK._classify_error({"found": True, "relations": []})
    assert "error_kind" not in ok


def test_base_url_resolution_order(monkeypatch):
    import nexus.discovery as discovery

    monkeypatch.setenv("KG_BASE_URL", "http://env-kg:8500")
    monkeypatch.setattr(discovery, "resolve_cached", lambda name: "")
    sdk = KgSDK()
    assert sdk.base_url == "http://env-kg:8500"

    monkeypatch.setattr(discovery, "resolve_cached",
                        lambda name: "http://10.100.0.3:8500" if name == "financialKG" else "")
    sdk2 = KgSDK()
    assert sdk2.base_url == "http://10.100.0.3:8500"

    sdk3 = KgSDK(base_url="http://explicit:1/")
    assert sdk3.base_url == "http://explicit:1"


def test_resolve_base_url_async_fallback(monkeypatch):
    import nexus.discovery as discovery

    monkeypatch.setattr(discovery, "resolve_cached", lambda name: "")
    monkeypatch.delenv("KG_BASE_URL", raising=False)

    async def fake_resolve(name, prefer="internal"):
        assert name == "financialKG"
        return "http://10.100.0.3:8500/"

    monkeypatch.setattr(discovery, "resolve_service", fake_resolve)
    sdk = KgSDK()
    assert sdk.base_url == ""
    assert asyncio.run(sdk.resolve_base_url()) == "http://10.100.0.3:8500"
    assert sdk.base_url == "http://10.100.0.3:8500"


def test_request_unavailable_when_base_url_empty(monkeypatch):
    import nexus.discovery as discovery

    monkeypatch.setattr(discovery, "resolve_cached", lambda name: "")
    monkeypatch.delenv("KG_BASE_URL", raising=False)

    async def fake_resolve(name, prefer="internal"):
        return ""

    monkeypatch.setattr(discovery, "resolve_service", fake_resolve)
    sdk = KgSDK()
    result = asyncio.run(sdk.entity_context("贵州茅台"))
    assert result["success"] is False and result["error_kind"] == "unavailable"


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            req = httpx.Request("GET", "http://kg.test:8500/x")
            resp = httpx.Response(self.status_code, json=self._payload, request=req)
            raise httpx.HTTPStatusError("err", request=req, response=resp)

    def json(self) -> dict:
        return self._payload


class _FakeClient:
    def __init__(self, response: _FakeResponse):
        self.response = response
        self.calls: list[tuple] = []

    async def request(self, method, path, headers=None, json=None, data=None, params=None):
        self.calls.append((method, path, headers, json, params))
        return self.response


def test_request_end_to_end_headers_and_auth_error(monkeypatch):
    sdk = KgSDK(base_url="http://kg.test:8500", service_token="tok")
    fake = _FakeClient(_FakeResponse(200, {"found": True, "relations": []}))

    async def fake_get_client():
        return fake

    monkeypatch.setattr(sdk, "_get_client", fake_get_client)
    result = asyncio.run(sdk.entity_context("贵州茅台", limit=3))
    assert result["found"] is True
    method, path, headers, _, params = fake.calls[0]
    assert (method, path) == ("GET", "/api/kg/internal/entity-context")
    assert headers["X-Service-Token"] == "tok"
    assert params == {"q": "贵州茅台", "limit": 3}

    sdk_auth = KgSDK(base_url="http://kg.test:8500", service_token="bad")
    fake_auth = _FakeClient(_FakeResponse(401, {"detail": "服务令牌无效"}))

    async def fake_get_client_auth():
        return fake_auth

    monkeypatch.setattr(sdk_auth, "_get_client", fake_get_client_auth)
    result_auth = asyncio.run(sdk_auth.entity_context("贵州茅台"))
    assert result_auth["success"] is False
    assert result_auth["error_kind"] == "auth"
    assert result_auth["status_code"] == 401
