"""Lion 配置变更监听：SSE 秒级失效本地缓存，断连自动退化为 TTL 轮询。

后端连 Lion `/api/v1/namespaces/{ns}/configs/watch`，收到非心跳帧即回调 on_change
（消费方清空本地配置缓存，下次读取回源）。任何异常静默退避重连，绝不 raise；
连接断开期间沿用 nexus.lion 的 TTL 缓存，热更新从「最长 TTL」提升到「秒级」。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx

from nexus.logging import get_logger

logger = get_logger("nexus.lion_watch")

_BACKOFF_MIN_S: float = 1.0
_BACKOFF_MAX_S: float = 60.0
_CONNECT_TIMEOUT_S: float = 5.0
_WRITE_TIMEOUT_S: float = 10.0


class LionWatcher:
    """订阅 Lion SSE 变更通道；命中变更即回调 on_change，断连按指数退避重连。"""

    def __init__(
        self,
        base_url: str,
        namespaces: list[str],
        service_token: str,
        on_change: Callable[[], None],
    ) -> None:
        self._base_url: str = base_url.rstrip("/")
        self._namespaces: list[str] = namespaces
        self._service_token: str = service_token
        self._on_change: Callable[[], None] = on_change
        self._tasks: list[asyncio.Task[None]] = []
        self._stopped: bool = False

    def start(self) -> None:
        if self._stopped or any(not task.done() for task in self._tasks):
            return
        for namespace in self._namespaces:
            self._tasks.append(asyncio.create_task(self._run(namespace)))

    async def stop(self) -> None:
        self._stopped = True
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        self._tasks = []

    def handle_line(self, line: str) -> None:
        if not line.startswith("data:"):
            return
        raw = line[5:].strip()
        if not raw:
            return
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return
        if isinstance(payload, dict) and payload.get("ping"):
            return
        self._on_change()

    async def _run(self, namespace: str) -> None:
        backoff = _BACKOFF_MIN_S
        while not self._stopped:
            try:
                await self._consume(namespace)
                backoff = _BACKOFF_MIN_S
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Lion watch 断连(ns=%s)，%.0fs 后重连: %s", namespace, backoff, exc
                )
                await asyncio.sleep(backoff)
                backoff = min(_BACKOFF_MAX_S, backoff * 2)
                continue
            await asyncio.sleep(_BACKOFF_MIN_S)

    async def _consume(self, namespace: str) -> None:
        timeout = httpx.Timeout(
            connect=_CONNECT_TIMEOUT_S,
            read=None,
            write=_WRITE_TIMEOUT_S,
            pool=_CONNECT_TIMEOUT_S,
        )
        headers = {"X-Config-Client": "sdk"}
        if self._service_token:
            headers["Authorization"] = f"Bearer {self._service_token}"
        async with httpx.AsyncClient(base_url=self._base_url, timeout=timeout) as client:
            async with client.stream(
                "GET",
                f"/api/v1/namespaces/{namespace}/configs/watch",
                headers=headers,
            ) as response:
                response.raise_for_status()
                logger.info("Lion watch 已连接(ns=%s)", namespace)
                async for line in response.aiter_lines():
                    if self._stopped:
                        break
                    self.handle_line(line)


__all__ = ["LionWatcher"]
