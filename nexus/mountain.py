"""Mountain 望岳服务客户端: 统一封装智能内容监测的搜索/爬取/RSS/深度研究能力."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

import httpx

from nexus.infra import get_moutain_config  # infra 内部键名，随 infra 收名轮一并处理
from nexus.ironman import get_init_app_name
from nexus.logging import get_logger
from nexus.service_client import get_service_token

logger = get_logger("nexus.mountain")


class MountainClient:
    """望岳(智能内容监测)服务客户端（旧名 MoutainClient 保留别名）.

    提供异步任务提交(带回调)与直接同步调用两种模式。
    """

    def __init__(self, base_url: str = "") -> None:
        self._client: Optional[httpx.AsyncClient] = None
        self._configured_base_url: str = ""
        self._base_url_override: str = (base_url or "").rstrip("/")

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._base_url_override:
            base_url = self._base_url_override
        else:
            cfg = await get_moutain_config()
            base_url = (cfg.get("base_url") or "").rstrip("/")
        if (
            self._client is not None
            and not self._client.is_closed
            and self._configured_base_url == base_url
        ):
            return self._client
        self._client = httpx.AsyncClient(timeout=30.0)
        self._configured_base_url = base_url
        return self._client

    async def _auth_headers(self) -> Dict[str, str]:
        from nexus.trace import outbound_headers

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        token: str = await get_service_token()
        if token:
            headers["X-Service-Token"] = token
        source_app = get_init_app_name() or os.environ.get("LION__NAMESPACE", "") or ""
        if source_app:
            headers["X-App-Name"] = source_app
        return outbound_headers(headers)

    async def _do(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        client = await self._ensure_client()
        try:
            resp = await client.request(
                method,
                f"{self._configured_base_url}{path}",
                json=payload,
                params=params,
                headers=await self._auth_headers(),
            )
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as exc:
            logger.error(
                "Moutain API %s HTTP error: %s, body=%s",
                path,
                exc.response.status_code,
                exc.response.text[:200],
            )
        except Exception as exc:
            logger.error("Moutain API %s error: %s: %s", path, type(exc).__name__, exc)
        return None

    async def _post(self, path: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return await self._do("POST", path, payload=payload)

    async def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        return await self._do("GET", path, params=params)

    # -- 异步任务提交模式(带回调) --

    async def submit_crawl_task(
        self,
        url: str,
        callback_url: str,
        source: str = "site",
        method: str = "GET",
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        form_data: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        response_type: str = "json",
        render: bool = False,
        csrf_pre_request: Optional[Dict[str, Any]] = None,
        callback_headers: Optional[Dict[str, str]] = None,
        timeout: float = 30.0,
    ) -> Optional[Dict[str, Any]]:
        """提交爬取任务(异步回调模式)."""
        payload = {
            "url": url,
            "method": method,
            "params": params,
            "json_body": json_body,
            "form_data": form_data,
            "headers": headers,
            "response_type": response_type,
            "render": render,
            "csrf_pre_request": csrf_pre_request,
            "callback_url": callback_url,
            "callback_headers": callback_headers,
            "source": source,
            "timeout": timeout,
        }
        # moutain 前缀已由 /api/v1/crawler 更名 /api/v1/gather（2026-10 生产 404 实锤）
        return await self._post("/api/v1/gather/execute", payload)

    async def submit_websearch_task(
        self,
        query: str,
        callback_url: str,
        source: str = "websearch",
        count: int = 10,
        search_engine: str = "search_std",
        content_size: str = "medium",
        callback_headers: Optional[Dict[str, str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """提交网页搜索任务(异步回调模式)."""
        payload = {
            "query": query,
            "count": count,
            "search_engine": search_engine,
            "content_size": content_size,
            "callback_url": callback_url,
            "callback_headers": callback_headers,
            "source": source,
        }
        return await self._post("/api/v1/gather/websearch", payload)

    async def submit_rss_task(
        self,
        url: str,
        callback_url: str,
        source: str = "rss",
        callback_headers: Optional[Dict[str, str]] = None,
        timeout: float = 30.0,
    ) -> Optional[Dict[str, Any]]:
        """提交RSS获取任务(异步回调模式)."""
        payload = {
            "url": url,
            "callback_url": callback_url,
            "callback_headers": callback_headers,
            "source": source,
            "timeout": timeout,
        }
        return await self._post("/api/v1/gather/fetch-rss", payload)

    async def submit_batch_websearch(
        self,
        queries: List[str],
        callback_url: str,
        source: str = "websearch",
        count: int = 10,
        callback_headers: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """批量提交网页搜索任务."""
        results: List[Dict[str, Any]] = []
        for query in queries:
            result = await self.submit_websearch_task(
                query=query,
                callback_url=callback_url,
                source=source,
                count=count,
                callback_headers=callback_headers,
            )
            if result:
                results.append(result)
        return results

    async def submit_batch_rss(
        self,
        urls: List[str],
        callback_url: str,
        source: str = "rss",
        callback_headers: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """批量提交RSS获取任务."""
        results: List[Dict[str, Any]] = []
        for url in urls:
            result = await self.submit_rss_task(
                url=url,
                callback_url=callback_url,
                source=source,
                callback_headers=callback_headers,
            )
            if result:
                results.append(result)
        return results

    # -- 直接调用模式(同步返回) --

    async def search(self, query: str, count: int = 6) -> List[Dict[str, Any]]:
        """直接搜索，返回搜索结果列表."""
        payload = {"query": query, "count": count, "enable_external_search": True}
        data = await self._post("/api/websearch/search", payload)
        if not data:
            return []
        if isinstance(data, dict) and data.get("code") == 401:
            return []
        result = data.get("search_result", []) if isinstance(data, dict) else []
        if not result and isinstance(data, dict) and isinstance(data.get("data"), dict):
            result = data["data"].get("search_result", [])
        return result

    async def crawl(self, url: str) -> Optional[Dict[str, Any]]:
        """直接采集指定URL，返回页面内容."""
        data = await self._post("/api/gather/crawl", {"url": url})
        if not data:
            return None
        payload = data.get("data") if isinstance(data, dict) else None
        if isinstance(payload, dict):
            metadata = payload.get("metadata") or {}
            return {
                "title": metadata.get("title", "") or payload.get("title", ""),
                "content": payload.get("content", ""),
                "url": url,
            }
        return None

    async def hot_news(self, page: int = 1, per_page: int = 20) -> Optional[Dict[str, Any]]:
        """获取热点新闻列表."""
        return await self._get("/api/topic/hot_news", {"page": page, "per_page": per_page})

    # -- 深度研究(异步任务+轮询) --

    async def research_task(
        self,
        question: str,
        max_iterations: int = 3,
        report_style: str = "comprehensive",
        extra_urls: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """提交深度研究任务，返回 {task_id, status}."""
        payload = {
            "question": question,
            "max_iterations": max_iterations,
            "report_style": report_style,
            "extra_urls": extra_urls or [],
        }
        return await self._post("/api/deepresearch/tasks", payload)

    async def research_task_result(self, task_id: str) -> Optional[Dict[str, Any]]:
        """查询深度研究任务，返回 task dict（status/report/material/error）."""
        data = await self._get(f"/api/deepresearch/tasks/{task_id}")
        if not isinstance(data, dict):
            return None
        task = data.get("task")
        return task if isinstance(task, dict) else None

    async def research(
        self,
        question: str,
        max_iterations: int = 3,
        report_style: str = "comprehensive",
        extra_urls: Optional[List[str]] = None,
        poll_interval: float = 2.0,
        timeout: float = 600.0,
    ) -> Dict[str, Any]:
        """提交深度研究并轮询至终态；返回 task dict（附 success 布尔）."""
        submitted = await self.research_task(question, max_iterations, report_style, extra_urls)
        task_id = str((submitted or {}).get("task_id") or "")
        if not task_id:
            return {"success": False, "error": "research task submit failed"}
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            await asyncio.sleep(poll_interval)
            task = await self.research_task_result(task_id)
            if not task:
                return {"success": False, "error": "research task result unavailable", "task_id": task_id}
            status = str(task.get("status") or "")
            if status == "succeeded":
                return {**task, "success": True}
            if status == "failed":
                return {**task, "success": False, "error": str(task.get("error") or "research failed")}
            if loop.time() > deadline:
                return {**task, "success": False, "error": "research timeout", "task_id": task_id}

    async def close(self) -> None:
        """关闭底层HTTP客户端."""
        if self._client:
            await self._client.aclose()
            self._client = None


_mountain_client: Optional[MountainClient] = None


def get_mountain_client() -> MountainClient:
    """获取全局共享的MountainClient实例."""
    global _mountain_client
    if _mountain_client is None:
        _mountain_client = MountainClient()
    return _mountain_client


def get_moutain_client() -> MountainClient:
    """旧名别名：等价 get_mountain_client（过渡期保留，随消费方迁移退役）."""
    return get_mountain_client()


# 旧类名别名（过渡期保留）
MoutainClient = MountainClient

__all__ = ["MountainClient", "MoutainClient", "get_mountain_client", "get_moutain_client"]
