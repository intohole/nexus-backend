"""Web 搜索服务薄门面：统一业务侧契约，直连 promptManager 网关统一代理。

r312 搜索供给栈扁平化重建：原委托链（ironman WebSearchTool→moutain suluseek→
nexus.web_search_providers 多引擎适配，r304 已删）收敛为单跳 httpx 调用网关
POST /web_search——网关侧持有 provider 编排（moutain 语料优先/豆包免费额度/
DeepSeek/智谱兜底+缓存+配额+熔断），本门面只做契约保持与凭证收口。

消费契约（九仓 guard 形态）：get_web_search_service().search(query, count, recency)
失败返回 []；search_with_context 编号列表+来源行；SpiderSearch*/包根三名导出。
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

import httpx

from nexus.infra import get_promptmanager_config
from nexus.logging import get_logger

logger = get_logger("nexus.web_search")

# recency 七值→网关四值降级：threeYears/fiveYears 网关不支持，降 oneYear
_RECENCY_FALLBACK = {"threeYears": "oneYear", "fiveYears": "oneYear"}
VALID_RECENCY_FILTERS = ("oneDay", "oneWeek", "oneMonth", "oneYear", "noLimit")

_GATEWAY_SEARCH_TIMEOUT = 30.0


class WebSearchService:
    _instance: Optional["WebSearchService"] = None
    _credentials: Optional[tuple[str, str]] = None
    _credentials_lock: Optional[asyncio.Lock] = None

    def __new__(cls) -> "WebSearchService":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    async def _ensure_credentials(self) -> tuple[str, str]:
        if self._credentials is not None:
            return self._credentials
        if WebSearchService._credentials_lock is None:
            WebSearchService._credentials_lock = asyncio.Lock()
        async with WebSearchService._credentials_lock:
            if self._credentials is None:
                cfg = await get_promptmanager_config()
                gw = str(cfg.get("gateway_url") or cfg.get("base_url") or "").rstrip("/")
                if gw and not gw.endswith("/api/gateway/v1"):
                    gw = gw + "/api/gateway/v1"
                api_key = str(cfg.get("api_key") or "")
                if gw and api_key:
                    self._credentials = (gw, api_key)
                return self._credentials or ("", "")
            return self._credentials

    async def search(
        self,
        query: str,
        count: int = 5,
        recency: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        if not query or not query.strip():
            return []
        base_url, api_key = await self._ensure_credentials()
        if not base_url or not api_key:
            logger.error("web_search gateway credentials unresolved, search degraded")
            return []
        body: dict[str, Any] = {
            "search_query": query.strip(),
            "count": max(1, min(int(count), 50)),
        }
        if recency:
            body["search_recency_filter"] = _RECENCY_FALLBACK.get(recency, recency)
        try:
            async with httpx.AsyncClient(timeout=_GATEWAY_SEARCH_TIMEOUT) as client:
                resp = await client.post(
                    f"{base_url}/web_search",
                    json=body,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                )
        except httpx.HTTPError as e:
            logger.error("Web search failed (query=%s): %s", query[:50], e)
            return []
        if resp.status_code != 200:
            logger.error("Web search gateway HTTP %s: %s", resp.status_code, resp.text[:200])
            return []
        data = resp.json()
        if not isinstance(data, dict) or data.get("error"):
            logger.error("Web search gateway error: %s", str(data.get("error") or "non-dict")[:200])
            return []
        return [item for item in (data.get("search_result") or []) if isinstance(item, dict)]

    async def search_with_context(
        self,
        query: str,
        count: int = 5,
        recency: Optional[str] = None,
        max_chars: Optional[int] = None,
    ) -> str:
        results = await self.search(query, count, recency=recency)
        if not results:
            return ""
        parts: list[str] = []
        for i, r in enumerate(results, 1):
            title = str(r.get("title", ""))
            content = str(r.get("content", ""))
            if max_chars is not None and max_chars > 0:
                content = content[:max_chars]
            media = str(r.get("media", ""))
            link = str(r.get("link", ""))
            if title and content:
                source = f" ({media})" if media else ""
                parts.append(f"{i}. {title}{source}\n   {content}")
                if link:
                    parts.append(f"   来源: {link}")
        return "\n".join(parts)

    async def close(self) -> None:
        self._credentials = None


_web_search_service: Optional[WebSearchService] = None


def get_web_search_service() -> WebSearchService:
    global _web_search_service
    if _web_search_service is None:
        _web_search_service = WebSearchService()
    return _web_search_service


class SpiderSearchResult:
    """单条搜索结果，统一业务侧搜索结果包装。"""

    def __init__(self, data: dict[str, Any]) -> None:
        self.title = data.get("title", "")
        self.content = data.get("content", "")
        self.link = data.get("link", "")
        self.media = data.get("media", "")
        self.refer = data.get("refer", "")
        self.publish_date = data.get("publish_date", "")


class SpiderSearchResponse:
    """搜索响应集合，统一业务侧搜索结果集合。"""

    def __init__(
        self,
        query: str,
        results: Optional[list[SpiderSearchResult]] = None,
        error: str = "",
    ) -> None:
        self.query = query
        self.success = bool(results) and not error
        self.results = results or []
        self.error = error


__all__ = ["WebSearchService"]
