"""画材 imageKit 素材 SDK：提交文字/参考图描述产出异步任务，轮询取回 PNG 素材。"""
from __future__ import annotations

import asyncio
import os

import httpx

from nexus.discovery import resolve_cached
from nexus.imagekit_sdk.models import (
    ImageAssetServiceError,
    ImageAssetServiceUnavailable,
    ImageAssetTaskFailed,
    ImageAssetTaskTimeout,
    ImageRef,
    ImageResult,
    ImageTask,
)

_DEFAULT_TIMEOUT_S = 10.0
_IMAGE_TIMEOUT_S = 30.0
_WAIT_INTERVAL_S = 1.0
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_MIN_PNG_BYTES = 128
_MAX_PNG_BYTES = 8 * 1024 * 1024
_MAX_DIM = 8192
_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


def base_url() -> str:
    env = os.environ.get("IMAGEKIT_BASE_URL", "").strip().rstrip("/")
    if env:
        return env
    try:
        return resolve_cached("imageKit").rstrip("/")
    except Exception:
        return ""


def available() -> bool:
    return bool(base_url())


async def _request(
    method: str,
    path: str,
    *,
    payload: dict[str, object] | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> tuple[int, dict[str, object]]:
    url = base_url()
    if not url:
        raise ImageAssetServiceUnavailable("素材服务地址不可用")
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            if method == "GET":
                response = await client.get(f"{url}{path}")
            else:
                response = await client.post(f"{url}{path}", json=payload or {})
            body: object = response.json() if response.content else {}
    except httpx.HTTPError as exc:
        raise ImageAssetServiceUnavailable(f"素材服务不可达：{type(exc).__name__}") from exc
    return response.status_code, body if isinstance(body, dict) else {}


async def _get_bytes(path: str, timeout_s: float = _IMAGE_TIMEOUT_S) -> bytes:
    url = base_url()
    if not url:
        raise ImageAssetServiceUnavailable("素材服务地址不可用")
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            response = await client.get(f"{url}{path}")
    except httpx.HTTPError as exc:
        raise ImageAssetServiceUnavailable(f"素材服务不可达：{type(exc).__name__}") from exc
    if response.status_code == 404:
        raise ImageAssetServiceError("素材不存在或已过期")
    if response.status_code != 200:
        raise ImageAssetServiceError(f"素材服务返回 HTTP {response.status_code}")
    return response.content


def _error_detail(data: dict[str, object], code: int) -> str:
    detail = data.get("detail")
    if detail:
        return str(detail)
    return f"素材服务返回 HTTP {code}"


def _check_png(data: bytes) -> None:
    if data[:8] != _PNG_MAGIC:
        raise ImageAssetServiceError("素材 PNG 文件头非法")
    if len(data) < 24:
        raise ImageAssetServiceError("素材 PNG 过短")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if not (1 <= width <= _MAX_DIM and 1 <= height <= _MAX_DIM):
        raise ImageAssetServiceError(f"素材 PNG 尺寸异常（{width}x{height}）")
    if not (_MIN_PNG_BYTES <= len(data) <= _MAX_PNG_BYTES):
        raise ImageAssetServiceError(f"素材 PNG 体积异常（{len(data)} bytes）")


def _parse_image(raw: object) -> ImageRef | None:
    if not isinstance(raw, dict):
        return None
    asset_id = str(raw.get("id") or "").strip()
    if not asset_id:
        return None
    return ImageRef(
        asset_id=asset_id,
        title=str(raw.get("title") or ""),
        profile=str(raw.get("profile") or ""),
        width=int(raw.get("width") or 0),
        height=int(raw.get("height") or 0),
        bytes=int(raw.get("bytes") or 0),
        has_thumb=bool(raw.get("has_thumb")),
        image_url=str(raw.get("image_url") or ""),
        thumb_url=str(raw.get("thumb_url") or ""),
        share_url=str(raw.get("share_url") or ""),
    )


def _parse_task(data: dict[str, object]) -> ImageTask:
    task_id = str(data.get("task_id") or "").strip()
    if not task_id:
        raise ImageAssetServiceError("素材服务响应缺少 task_id")
    status = str(data.get("status") or "").strip()
    if status not in _STATUSES:
        raise ImageAssetServiceError(f"素材服务响应状态异常：{status[:40]}")
    return ImageTask(
        task_id=task_id,
        status=status,
        image=_parse_image(data.get("asset")),
        error=str(data.get("error") or ""),
    )


async def submit_image(
    description: str,
    *,
    title: str = "",
    profile: str = "subject",
    params: dict[str, object] | None = None,
    image_base64: str = "",
    client_request_id: str = "",
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> ImageTask:
    text = str(description or "").strip()
    image = str(image_base64 or "").strip()
    if not text and not image:
        raise ImageAssetServiceError("素材描述不能为空")
    payload: dict[str, object] = {"description": text}
    if title:
        payload["title"] = title
    if profile:
        payload["profile"] = profile
    if params:
        payload["params"] = dict(params)
    if image:
        payload["image_base64"] = image
    if client_request_id:
        payload["client_request_id"] = client_request_id
    code, data = await _request(
        "POST", "/api/images/tasks", payload=payload, timeout_s=timeout_s,
    )
    if code == 429:
        raise ImageAssetServiceUnavailable(_error_detail(data, code))
    if code not in (200, 202):
        raise ImageAssetServiceError(_error_detail(data, code))
    return _parse_task(data)


async def get_image_task(
    task_id: str, *, timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> ImageTask:
    clean = str(task_id or "").strip()
    if not clean:
        raise ImageAssetServiceError("task_id 不能为空")
    code, data = await _request("GET", f"/api/images/tasks/{clean}", timeout_s=timeout_s)
    if code == 404:
        raise ImageAssetServiceError("素材任务不存在或已过期")
    if code != 200:
        raise ImageAssetServiceError(_error_detail(data, code))
    return _parse_task(data)


async def cancel_image_task(
    task_id: str, *, timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    clean = str(task_id or "").strip()
    if not clean:
        raise ImageAssetServiceError("task_id 不能为空")
    code, data = await _request(
        "POST", f"/api/images/tasks/{clean}/cancel", payload={}, timeout_s=timeout_s,
    )
    if code == 404:
        return False
    if code != 200:
        raise ImageAssetServiceError(_error_detail(data, code))
    return bool(data.get("ok"))


async def wait_image(
    task_id: str, *, timeout_s: float = 180.0, interval_s: float = _WAIT_INTERVAL_S,
) -> ImageTask:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout_s))
    interval = max(0.05, float(interval_s))
    while True:
        task = await get_image_task(task_id)
        if task.status == "succeeded":
            if task.image is None:
                raise ImageAssetServiceError("素材任务成功但缺少素材结果")
            return task
        if task.status in ("failed", "cancelled"):
            message = task.error or ("任务已取消" if task.status == "cancelled" else "素材生成失败")
            raise ImageAssetTaskFailed(message, task.status)
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise ImageAssetTaskTimeout(f"等待素材任务超时（{timeout_s:.0f}s）")
        await asyncio.sleep(min(interval, remaining))


async def fetch_image(asset_id: str, *, timeout_s: float = _IMAGE_TIMEOUT_S) -> bytes:
    clean = str(asset_id or "").strip()
    if not clean:
        raise ImageAssetServiceError("asset_id 不能为空")
    data = await _get_bytes(f"/api/images/{clean}/image.png", timeout_s=timeout_s)
    _check_png(data)
    return data


async def fetch_thumb(asset_id: str, *, timeout_s: float = _IMAGE_TIMEOUT_S) -> bytes:
    clean = str(asset_id or "").strip()
    if not clean:
        raise ImageAssetServiceError("asset_id 不能为空")
    data = await _get_bytes(f"/api/images/{clean}/thumb.png", timeout_s=timeout_s)
    _check_png(data)
    return data


async def generate_image(
    description: str,
    *,
    title: str = "",
    profile: str = "subject",
    params: dict[str, object] | None = None,
    image_base64: str = "",
    timeout_s: float = 180.0,
    interval_s: float = _WAIT_INTERVAL_S,
) -> ImageResult:
    task = await submit_image(
        description, title=title, profile=profile, params=params, image_base64=image_base64,
    )
    done = await wait_image(task.task_id, timeout_s=timeout_s, interval_s=interval_s)
    image = done.image
    if image is None:
        raise ImageAssetServiceError("素材任务成功但缺少素材结果")
    png = await fetch_image(image.asset_id)
    return ImageResult(task_id=done.task_id, image=image, png=png)


__all__ = [
    "available",
    "base_url",
    "cancel_image_task",
    "fetch_image",
    "fetch_thumb",
    "generate_image",
    "get_image_task",
    "submit_image",
    "wait_image",
]
