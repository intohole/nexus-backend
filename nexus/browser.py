"""browserHub 客户端薄门面：渲染页证据原语（snapshot/aria/extract/render），供业务仓复用。

r312 重建：r304 曾整模块退役（消费面悬空，xunji evidence_shot 静默失效）——
按 S269 搜索面重建决策卡同窗薄重建。寻址与鉴权复用 nexus 在役原语（discovery
注册表 + UC service token），错误契约与 r249 壳同构（BrowserHubError 三字段）。
storage_state 仅请求级透传（browserhub 服务端零落盘）。
消费方一行式：rel = (await snapshot(url))["asset_rel"]。
render 为 r313 补档：r312 重建漏带该方法，arcade asset_gen/smoke_views 两处
lazy import 断链致生产静默降级（ImportError 被 fail-open 吞）。
"""
from __future__ import annotations

import os
from typing import Any, Optional

import httpx

from nexus.discovery import get_registry, resolve_cached
from nexus.logging import get_logger
from nexus.service_client import get_service_token
from nexus.trace import outbound_headers

logger = get_logger("nexus.browser")


class BrowserHubError(RuntimeError):
    """browserHub 调用失败。429 busy 携带结构化退避面，其余错误三字段为 None。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        retry_after_ms: Optional[int] = None,
        queue_depth: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_ms = retry_after_ms
        self.queue_depth = queue_depth


def get_browserhub_base_url() -> str:
    cached = resolve_cached("browserhub")
    if cached:
        return cached.rstrip("/")
    env_url = os.environ.get("BROWSERHUB_BASE_URL", "").rstrip("/")
    if env_url:
        return env_url
    return get_registry().bootstrap("browserhub")


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except Exception:
        return resp.text[:200] or resp.reason_phrase
    return str(body.get("detail") or body)[:200]


class BrowserHubClient:
    def __init__(
        self,
        base_url: str = "",
        timeout: float = 180.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._base_url = (base_url or get_browserhub_base_url()).rstrip("/")
        self._timeout = timeout
        self._transport = transport

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict:
        token = await get_service_token()
        headers = outbound_headers({"X-Service-Token": token} if token else None)
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
            try:
                resp = await client.request(
                    method, f"{self._base_url}{path}", json=payload, headers=headers
                )
            except httpx.HTTPError as exc:
                raise BrowserHubError(f"browserhub 不可达: {exc}") from exc
        if resp.status_code not in (200, 201):
            retry_after: Optional[int] = None
            queue_depth: Optional[int] = None
            if resp.status_code == 429:
                try:
                    busy = resp.json().get("detail") or {}
                    retry_after = busy.get("retry_after_ms")
                    queue_depth = busy.get("queue_depth")
                except Exception:
                    pass
            raise BrowserHubError(
                f"browserhub {resp.status_code}: {_detail(resp)}",
                status_code=resp.status_code,
                retry_after_ms=retry_after,
                queue_depth=queue_depth,
            )
        return resp.json() if resp.content else {}

    async def _post(self, path: str, payload: dict[str, Any]) -> dict:
        return await self._request("POST", path, payload)

    async def snapshot(
        self,
        url: str,
        *,
        viewport: Optional[dict[str, int]] = None,
        theme: str = "light",
        full_page: bool = False,
        wait_until: str = "networkidle",
        storage_state: Optional[dict] = None,
        asset_app: Optional[str] = None,
        include_aria: bool = False,
        block_media: Optional[bool] = None,
        allow_private: Optional[bool] = None,
    ) -> dict:
        payload: dict[str, Any] = {
            "url": url,
            "theme": theme,
            "full_page": full_page,
            "wait_until": wait_until,
            "include_aria": include_aria,
        }
        if viewport:
            payload["viewport"] = viewport
        if storage_state is not None:
            payload["storage_state"] = storage_state
        if asset_app:
            payload["asset_app"] = asset_app
        if block_media is not None:
            payload["block_media"] = block_media
        if allow_private is not None:
            payload["allow_private"] = allow_private
        return await self._post("/api/browser/v1/snapshot", payload)

    async def aria(
        self,
        url: str,
        *,
        viewport: Optional[dict[str, int]] = None,
        theme: str = "light",
        wait_until: str = "networkidle",
        storage_state: Optional[dict] = None,
        aria_mode: str = "ai",
        aria_depth: Optional[int] = None,
        block_media: Optional[bool] = None,
        allow_private: Optional[bool] = None,
    ) -> dict:
        payload: dict[str, Any] = {
            "url": url,
            "theme": theme,
            "wait_until": wait_until,
            "aria_mode": aria_mode,
        }
        if viewport:
            payload["viewport"] = viewport
        if storage_state is not None:
            payload["storage_state"] = storage_state
        if aria_depth is not None:
            payload["aria_depth"] = aria_depth
        if block_media is not None:
            payload["block_media"] = block_media
        if allow_private is not None:
            payload["allow_private"] = allow_private
        return await self._post("/api/browser/v1/aria", payload)

    async def extract(
        self,
        url: str,
        *,
        viewport: Optional[dict[str, int]] = None,
        wait_until: str = "networkidle",
        fmt: str = "text",
        storage_state: Optional[dict] = None,
        wait_selector: Optional[str] = None,
        block_media: Optional[bool] = None,
        allow_private: Optional[bool] = None,
    ) -> dict:
        payload: dict[str, Any] = {"url": url, "wait_until": wait_until, "format": fmt}
        if viewport:
            payload["viewport"] = viewport
        if storage_state is not None:
            payload["storage_state"] = storage_state
        if wait_selector:
            payload["wait_selector"] = wait_selector
        if block_media is not None:
            payload["block_media"] = block_media
        if allow_private is not None:
            payload["allow_private"] = allow_private
        return await self._post("/api/browser/v1/extract", payload)

    async def render(
        self,
        html: str,
        *,
        viewport: Optional[dict[str, int]] = None,
        page: Optional[int] = None,
        pages_selector: Optional[str] = None,
        shot_selector: Optional[str] = None,
        settle_ms: Optional[int] = None,
        omit_background: Optional[bool] = None,
    ) -> dict:
        payload: dict[str, Any] = {"html": html}
        if viewport:
            payload["viewport"] = viewport
        if page is not None:
            payload["page"] = page
        if pages_selector is not None:
            payload["pages_selector"] = pages_selector
        if shot_selector is not None:
            payload["shot_selector"] = shot_selector
        if settle_ms is not None:
            payload["settle_ms"] = settle_ms
        if omit_background is not None:
            payload["omit_background"] = omit_background
        return await self._post("/api/browser/v1/render", payload)

    async def open_session(self, payload: dict[str, Any]) -> dict:
        return await self._request("POST", "/api/browser/v1/sessions", payload)

    async def act(self, session_id: str, payload: dict[str, Any]) -> dict:
        return await self._request(
            "POST", f"/api/browser/v1/sessions/{session_id}/act", payload
        )

    async def close_session(self, session_id: str) -> dict:
        return await self._request("DELETE", f"/api/browser/v1/sessions/{session_id}")

    async def ready(self) -> dict:
        return await self._request("GET", "/ready")

    async def pool_stats(self) -> dict:
        return await self._request("GET", "/api/_internal/pool")


_client: Optional[BrowserHubClient] = None


def get_browser_client() -> BrowserHubClient:
    global _client
    if _client is None:
        _client = BrowserHubClient()
    return _client


async def snapshot(url: str, **kwargs: object) -> dict:
    return await get_browser_client().snapshot(url, **kwargs)


async def aria(url: str, **kwargs: object) -> dict:
    return await get_browser_client().aria(url, **kwargs)


async def extract(url: str, **kwargs: object) -> dict:
    return await get_browser_client().extract(url, **kwargs)


async def render(html: str, **kwargs: object) -> dict:
    return await get_browser_client().render(html, **kwargs)


async def open_session(payload: dict[str, Any]) -> dict:
    return await get_browser_client().open_session(payload)


async def act(session_id: str, payload: dict[str, Any]) -> dict:
    return await get_browser_client().act(session_id, payload)


async def close_session(session_id: str) -> dict:
    return await get_browser_client().close_session(session_id)


async def ready() -> dict:
    return await get_browser_client().ready()


async def pool_stats() -> dict:
    return await get_browser_client().pool_stats()


__all__ = [
    "BrowserHubClient",
    "BrowserHubError",
    "get_browser_client",
    "get_browserhub_base_url",
    "snapshot",
    "aria",
    "extract",
    "render",
    "open_session",
    "act",
    "close_session",
    "ready",
    "pool_stats",
]
