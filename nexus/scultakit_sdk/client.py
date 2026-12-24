"""scultaKit 素材 SDK：提交文字/图片描述产出异步任务，轮询取回素材（GLB/预览）。"""
from __future__ import annotations

import asyncio
import os

import httpx

from nexus.discovery import resolve_cached
from nexus.scultakit_sdk.models import (
    AssetAnnotation,
    AssetRef,
    AssetResult,
    AssetServiceError,
    AssetServiceUnavailable,
    AssetTask,
    AssetTaskFailed,
    AssetTaskTimeout,
)

_DEFAULT_TIMEOUT_S = 10.0
_GLB_TIMEOUT_S = 30.0
_WAIT_INTERVAL_S = 1.0
_GLB_MAGIC = b"glTF"
_MIN_GLB_BYTES = 256
_MAX_GLB_BYTES = 2 * 1024 * 1024
_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


def base_url() -> str:
    env = os.environ.get("SCULTAKIT_BASE_URL", "").strip().rstrip("/")
    if env:
        return env
    try:
        return resolve_cached("scultaKit").rstrip("/")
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
        raise AssetServiceUnavailable("素材服务地址不可用")
    try:
        async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=True) as client:
            if method == "GET":
                response = await client.get(f"{url}{path}")
            else:
                response = await client.post(f"{url}{path}", json=payload or {})
            body: object = response.json() if response.content else {}
    except httpx.HTTPError as exc:
        raise AssetServiceUnavailable(f"素材服务不可达：{type(exc).__name__}") from exc
    return response.status_code, body if isinstance(body, dict) else {}


async def _get_bytes(path: str, timeout_s: float = _GLB_TIMEOUT_S) -> bytes:
    url = base_url()
    if not url:
        raise AssetServiceUnavailable("素材服务地址不可用")
    try:
        async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=True) as client:
            response = await client.get(f"{url}{path}")
    except httpx.HTTPError as exc:
        raise AssetServiceUnavailable(f"素材服务不可达：{type(exc).__name__}") from exc
    if response.status_code == 404:
        raise AssetServiceError("素材不存在或已过期")
    if response.status_code != 200:
        raise AssetServiceError(f"素材服务返回 HTTP {response.status_code}")
    return response.content


def _error_detail(data: dict[str, object], code: int) -> str:
    detail = data.get("detail")
    if detail:
        return str(detail)
    return f"素材服务返回 HTTP {code}"


def _parse_annotation(raw: object) -> AssetAnnotation | None:
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()
    at_raw = raw.get("at")
    if not text or not isinstance(at_raw, list) or len(at_raw) < 3:
        return None
    try:
        at = (float(at_raw[0]), float(at_raw[1]), float(at_raw[2]))
    except (TypeError, ValueError):
        return None
    return AssetAnnotation(text=text, at=at)


def _parse_annotations(raw: object) -> tuple[AssetAnnotation, ...]:
    if not isinstance(raw, list):
        return ()
    items: list[AssetAnnotation] = []
    for item in raw:
        annotation = _parse_annotation(item)
        if annotation is not None:
            items.append(annotation)
    return tuple(items)


def _parse_asset(raw: object) -> AssetRef | None:
    if not isinstance(raw, dict):
        return None
    asset_id = str(raw.get("id") or "").strip()
    if not asset_id:
        return None
    return AssetRef(
        asset_id=asset_id,
        title=str(raw.get("title") or ""),
        summary=str(raw.get("summary") or ""),
        bytes=int(raw.get("bytes") or 0),
        has_preview=bool(raw.get("has_preview")),
        glb_url=str(raw.get("glb_url") or ""),
        preview_url=str(raw.get("preview_url") or ""),
        share_url=str(raw.get("share_url") or ""),
        annotations=_parse_annotations(raw.get("annotations")),
    )


def _parse_task(data: dict[str, object]) -> AssetTask:
    task_id = str(data.get("task_id") or "").strip()
    if not task_id:
        raise AssetServiceError("素材服务响应缺少 task_id")
    status = str(data.get("status") or "").strip()
    if status not in _STATUSES:
        raise AssetServiceError(f"素材服务响应状态异常：{status[:40]}")
    return AssetTask(
        task_id=task_id,
        status=status,
        asset=_parse_asset(data.get("asset")),
        error=str(data.get("error") or ""),
    )


def _check_glb(data: bytes) -> None:
    if not data.startswith(_GLB_MAGIC) or len(data) < 12:
        raise AssetServiceError("素材 GLB 文件头非法")
    total = int.from_bytes(data[8:12], "little")
    if total != len(data):
        raise AssetServiceError(f"素材 GLB 长度字段与实际不符（{total} != {len(data)}）")
    if not (_MIN_GLB_BYTES <= len(data) <= _MAX_GLB_BYTES):
        raise AssetServiceError(f"素材 GLB 体积异常（{len(data)} bytes）")


async def submit_asset(
    description: str,
    *,
    title: str = "",
    image_base64: str = "",
    client_request_id: str = "",
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> AssetTask:
    text = str(description or "").strip()
    image = str(image_base64 or "").strip()
    if not text and not image:
        raise AssetServiceError("素材描述不能为空")
    payload: dict[str, object] = {"description": text}
    if title:
        payload["title"] = title
    if image:
        payload["image_base64"] = image
    if client_request_id:
        payload["client_request_id"] = client_request_id
    code, data = await _request(
        "POST", "/api/assets/tasks", payload=payload, timeout_s=timeout_s,
    )
    if code == 429:
        raise AssetServiceUnavailable(_error_detail(data, code))
    if code not in (200, 202):
        raise AssetServiceError(_error_detail(data, code))
    return _parse_task(data)


async def get_asset_task(
    task_id: str, *, timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> AssetTask:
    clean = str(task_id or "").strip()
    if not clean:
        raise AssetServiceError("task_id 不能为空")
    code, data = await _request("GET", f"/api/assets/tasks/{clean}", timeout_s=timeout_s)
    if code == 404:
        raise AssetServiceError("素材任务不存在或已过期")
    if code != 200:
        raise AssetServiceError(_error_detail(data, code))
    return _parse_task(data)


async def cancel_asset_task(
    task_id: str, *, timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    clean = str(task_id or "").strip()
    if not clean:
        raise AssetServiceError("task_id 不能为空")
    code, data = await _request(
        "POST", f"/api/assets/tasks/{clean}/cancel", payload={}, timeout_s=timeout_s,
    )
    if code == 404:
        return False
    if code != 200:
        raise AssetServiceError(_error_detail(data, code))
    return bool(data.get("ok"))


async def wait_asset(
    task_id: str, *, timeout_s: float = 180.0, interval_s: float = _WAIT_INTERVAL_S,
) -> AssetTask:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout_s))
    interval = max(0.05, float(interval_s))
    while True:
        task = await get_asset_task(task_id)
        if task.status == "succeeded":
            if task.asset is None:
                raise AssetServiceError("素材任务成功但缺少素材结果")
            return task
        if task.status in ("failed", "cancelled"):
            message = task.error or ("任务已取消" if task.status == "cancelled" else "素材生成失败")
            raise AssetTaskFailed(message, task.status)
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssetTaskTimeout(f"等待素材任务超时（{timeout_s:.0f}s）")
        await asyncio.sleep(min(interval, remaining))


async def fetch_asset_glb(asset_id: str, *, timeout_s: float = _GLB_TIMEOUT_S) -> bytes:
    clean = str(asset_id or "").strip()
    if not clean:
        raise AssetServiceError("asset_id 不能为空")
    data = await _get_bytes(f"/api/assets/{clean}/glb", timeout_s=timeout_s)
    _check_glb(data)
    return data


async def fetch_asset_preview(asset_id: str, *, timeout_s: float = _GLB_TIMEOUT_S) -> bytes:
    clean = str(asset_id or "").strip()
    if not clean:
        raise AssetServiceError("asset_id 不能为空")
    return await _get_bytes(f"/api/assets/{clean}/preview.png", timeout_s=timeout_s)


async def generate_asset(
    description: str,
    *,
    title: str = "",
    image_base64: str = "",
    timeout_s: float = 180.0,
    interval_s: float = _WAIT_INTERVAL_S,
) -> AssetResult:
    task = await submit_asset(description, title=title, image_base64=image_base64)
    done = await wait_asset(task.task_id, timeout_s=timeout_s, interval_s=interval_s)
    asset = done.asset
    if asset is None:
        raise AssetServiceError("素材任务成功但缺少素材结果")
    glb = await fetch_asset_glb(asset.asset_id)
    return AssetResult(task_id=done.task_id, asset=asset, glb=glb)


__all__ = [
    "available",
    "base_url",
    "cancel_asset_task",
    "fetch_asset_glb",
    "fetch_asset_preview",
    "generate_asset",
    "get_asset_task",
    "submit_asset",
    "wait_asset",
]
