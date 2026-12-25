"""素材类 kit SDK 共用脚手架：imageKit/scultaKit/toneKit 三兄弟 HTTP 请求/取字节/任务头校验/轮询单源。"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from types import ModuleType
from typing import Awaitable, Callable, Optional, TypeVar

TaskT = TypeVar("TaskT")


@dataclass(frozen=True)
class KitSpec:
    noun: str
    env_var: str
    discovery_name: str
    unavailable_exc: type[Exception]
    error_exc: type[Exception]
    statuses: tuple[str, ...]
    request_follow_redirects: bool = False
    bytes_follow_redirects: bool = False

    @property
    def label(self) -> str:
        return f"{self.noun}服务"


def resolve_base_url(spec: KitSpec, resolve_cached: Callable[[str], str]) -> str:
    try:
        cached = resolve_cached(spec.discovery_name).strip().rstrip("/")
    except Exception:
        cached = ""
    if cached:
        return cached
    return os.environ.get(spec.env_var, "").strip().rstrip("/")


def available(base_url: str) -> bool:
    return bool(base_url)


async def request(
    httpx_mod: ModuleType,
    base_url: str,
    spec: KitSpec,
    method: str,
    path: str,
    *,
    payload: Optional[dict[str, object]] = None,
    timeout_s: float,
) -> tuple[int, dict[str, object]]:
    if not base_url:
        raise spec.unavailable_exc(f"{spec.label}地址不可用")
    try:
        async with httpx_mod.AsyncClient(
            timeout=timeout_s, follow_redirects=spec.request_follow_redirects
        ) as client:
            if method == "GET":
                response = await client.get(f"{base_url}{path}")
            else:
                response = await client.post(f"{base_url}{path}", json=payload or {})
            body: object = response.json() if response.content else {}
    except httpx_mod.HTTPError as exc:
        raise spec.unavailable_exc(f"{spec.label}不可达：{type(exc).__name__}") from exc
    return response.status_code, body if isinstance(body, dict) else {}


async def get_bytes(
    httpx_mod: ModuleType,
    base_url: str,
    spec: KitSpec,
    path: str,
    *,
    timeout_s: float,
) -> bytes:
    if not base_url:
        raise spec.unavailable_exc(f"{spec.label}地址不可用")
    try:
        async with httpx_mod.AsyncClient(
            timeout=timeout_s, follow_redirects=spec.bytes_follow_redirects
        ) as client:
            response = await client.get(f"{base_url}{path}")
    except httpx_mod.HTTPError as exc:
        raise spec.unavailable_exc(f"{spec.label}不可达：{type(exc).__name__}") from exc
    if response.status_code == 404:
        raise spec.error_exc(f"{spec.noun}不存在或已过期")
    if response.status_code != 200:
        raise spec.error_exc(f"{spec.label}返回 HTTP {response.status_code}")
    return response.content


def error_detail(spec: KitSpec, data: dict[str, object], code: int) -> str:
    detail = data.get("detail")
    if detail:
        return str(detail)
    return f"{spec.label}返回 HTTP {code}"


def task_header(spec: KitSpec, data: dict[str, object]) -> tuple[str, str]:
    task_id = str(data.get("task_id") or "").strip()
    if not task_id:
        raise spec.error_exc(f"{spec.label}响应缺少 task_id")
    status = str(data.get("status") or "").strip()
    if status not in spec.statuses:
        raise spec.error_exc(f"{spec.label}响应状态异常：{status[:40]}")
    return task_id, status


async def wait_task(
    fetch: Callable[[str], Awaitable[TaskT]],
    task_id: str,
    *,
    spec: KitSpec,
    timeout_s: float,
    interval_s: float,
    failure_exc: Callable[[str, str], Exception],
    timeout_exc: Callable[[str], Exception],
    on_ready: Callable[[TaskT], None],
) -> TaskT:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout_s))
    interval = max(0.05, float(interval_s))
    while True:
        task = await fetch(task_id)
        status = str(getattr(task, "status", ""))
        if status == "succeeded":
            on_ready(task)
            return task
        if status in ("failed", "cancelled"):
            error = str(getattr(task, "error", "") or "")
            message = error or ("任务已取消" if status == "cancelled" else f"{spec.noun}生成失败")
            raise failure_exc(message, status)
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise timeout_exc(f"等待{spec.noun}任务超时（{timeout_s:.0f}s）")
        await asyncio.sleep(min(interval, remaining))


__all__ = [
    "KitSpec",
    "available",
    "error_detail",
    "get_bytes",
    "request",
    "resolve_base_url",
    "task_header",
    "wait_task",
]
