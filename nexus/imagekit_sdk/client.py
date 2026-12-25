"""画材 imageKit 素材 SDK：提交文字/参考图描述产出异步任务，轮询取回 PNG 素材。"""
from __future__ import annotations

import httpx

from nexus import kit_sdk_base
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

_SPEC = kit_sdk_base.KitSpec(
    noun="素材",
    env_var="IMAGEKIT_BASE_URL",
    discovery_name="imageKit",
    unavailable_exc=ImageAssetServiceUnavailable,
    error_exc=ImageAssetServiceError,
    statuses=_STATUSES,
)


def base_url() -> str:
    return kit_sdk_base.resolve_base_url(_SPEC, resolve_cached)


def available() -> bool:
    return kit_sdk_base.available(base_url())


async def _request(
    method: str,
    path: str,
    *,
    payload: dict[str, object] | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> tuple[int, dict[str, object]]:
    return await kit_sdk_base.request(
        httpx, base_url(), _SPEC, method, path, payload=payload, timeout_s=timeout_s,
    )


async def _get_bytes(path: str, timeout_s: float = _IMAGE_TIMEOUT_S) -> bytes:
    return await kit_sdk_base.get_bytes(httpx, base_url(), _SPEC, path, timeout_s=timeout_s)


def _error_detail(data: dict[str, object], code: int) -> str:
    return kit_sdk_base.error_detail(_SPEC, data, code)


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
    task_id, status = kit_sdk_base.task_header(_SPEC, data)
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


def _require_image(task: ImageTask) -> None:
    if task.image is None:
        raise ImageAssetServiceError("素材任务成功但缺少素材结果")


async def wait_image(
    task_id: str, *, timeout_s: float = 180.0, interval_s: float = _WAIT_INTERVAL_S,
) -> ImageTask:
    return await kit_sdk_base.wait_task(
        get_image_task,
        task_id,
        spec=_SPEC,
        timeout_s=timeout_s,
        interval_s=interval_s,
        failure_exc=ImageAssetTaskFailed,
        timeout_exc=ImageAssetTaskTimeout,
        on_ready=_require_image,
    )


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
