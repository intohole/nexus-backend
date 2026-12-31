"""financialKG 知识图谱 SDK 客户端：实体关系上下文 / 内容摄入 / 公司代码回填。"""
from __future__ import annotations

import os

import httpx

from nexus.sdk_base import BaseAsyncClient

_AUTH_STATUS_CODES = (401, 403)


class KgSDK(BaseAsyncClient):
    service_name = "financialKG"

    def __init__(
        self,
        base_url: str = "",
        service_token: str = "",
        timeout: float = 30.0,
    ) -> None:
        if not base_url:
            from nexus.discovery import resolve_cached

            base_url = resolve_cached("financialKG") or os.environ.get("KG_BASE_URL", "")
        super().__init__(base_url, timeout=timeout)
        self._service_token = service_token

    async def resolve_base_url(self) -> str:
        if self.base_url:
            return self.base_url
        from nexus.discovery import resolve_service

        url = await resolve_service("financialKG")
        self.base_url = (url or "").rstrip("/")
        return self.base_url

    async def __aenter__(self) -> KgSDK:
        await self.resolve_base_url()
        await self._get_client()
        return self

    def _resolve_token(self) -> str:
        return self._service_token or os.environ.get("SERVICE_TOKEN", "")

    async def _headers(self) -> dict[str, str]:
        token = self._resolve_token()
        return {"X-Service-Token": token} if token else {}

    def _status_error(self, exc: httpx.HTTPStatusError) -> dict[str, object]:
        result = super()._status_error(exc)
        result["status_code"] = exc.response.status_code
        return result

    @staticmethod
    def _classify_error(result: dict[str, object]) -> dict[str, object]:
        if result.get("success") is not False:
            return result
        if result.get("status_code") in _AUTH_STATUS_CODES:
            result["error_kind"] = "auth"
        elif "timeout" in str(result.get("detail") or "").lower():
            result["error_kind"] = "timeout"
        else:
            result.setdefault("error_kind", "error")
        return result

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_data: dict[str, object] | None = None,
        data: dict[str, object] | None = None,
        params: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if not await self.resolve_base_url():
            return {"success": False, "detail": f"{self.service_name} 地址不可用", "error_kind": "unavailable"}
        result = await super()._request(method, path, json_data=json_data, data=data, params=params)
        return self._classify_error(result)

    async def entity_context(self, q: str, limit: int = 8) -> dict[str, object]:
        """实体关系上下文（中心图谱纯读，实体名/代码/简称经别名表自动解析）。"""
        return await self._request(
            "GET", "/api/kg/internal/entity-context",
            params={"q": q, "limit": limit},
        )

    async def ingest_content(self, payload: dict[str, object]) -> dict[str, object]:
        """内部服务摄入内容构建知识图谱（title/content/url/source/publish_time）。"""
        return await self._request("POST", "/api/kg/ingest-internal", json_data=payload)

    async def upsert_company_codes(self, companies: list[dict[str, object]]) -> dict[str, object]:
        """回填 A 股公司代码与别名到实体别名表（单批 ≤1000 家）。"""
        return await self._request(
            "POST", "/api/kg/admin/upsert-company-codes",
            json_data={"companies": companies},
        )
