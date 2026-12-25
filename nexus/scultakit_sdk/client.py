"""scultaKit 素材 SDK：提交文字/图片描述产出异步任务，轮询取回素材（GLB/预览）。"""
from __future__ import annotations

import httpx

from nexus import kit_sdk_base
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

_SPEC = kit_sdk_base.KitSpec(
    noun="素材",
    env_var="SCULTAKIT_BASE_URL",
    discovery_name="scultaKit",
    unavailable_exc=AssetServiceUnavailable,
    error_exc=AssetServiceError,
    statuses=_STATUSES,
    request_follow_redirects=True,
    bytes_follow_redirects=True,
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


async def _get_bytes(path: str, timeout_s: float = _GLB_TIMEOUT_S) -> bytes:
    return await kit_sdk_base.get_bytes(httpx, base_url(), _SPEC, path, timeout_s=timeout_s)


def _error_detail(data: dict[str, object], code: int) -> str:
    return kit_sdk_base.error_detail(_SPEC, data, code)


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
    task_id, status = kit_sdk_base.task_header(_SPEC, data)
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


def _require_asset(task: AssetTask) -> None:
    if task.asset is None:
        raise AssetServiceError("素材任务成功但缺少素材结果")


async def wait_asset(
    task_id: str, *, timeout_s: float = 180.0, interval_s: float = _WAIT_INTERVAL_S,
) -> AssetTask:
    return await kit_sdk_base.wait_task(
        get_asset_task,
        task_id,
        spec=_SPEC,
        timeout_s=timeout_s,
        interval_s=interval_s,
        failure_exc=AssetTaskFailed,
        timeout_exc=AssetTaskTimeout,
        on_ready=_require_asset,
    )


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


async def generate_scene(
    spec: dict[str, object],
    *,
    bundle_id: str = "",
    timeout_s: float = 240.0,
) -> dict[str, object]:
    if not isinstance(spec, dict) or not spec.get("items"):
        raise AssetServiceError("场景 spec 不能为空（需含 items）")
    payload: dict[str, object] = {"spec": spec}
    if bundle_id:
        payload["bundle_id"] = bundle_id
    code, data = await _request("POST", "/api/scene", payload=payload, timeout_s=timeout_s)
    if code == 429:
        raise AssetServiceUnavailable(_error_detail(data, code))
    if code != 200:
        raise AssetServiceError(_error_detail(data, code))
    return data


async def fetch_scene_bundle(
    scene_id: str,
    items: list[str],
    *,
    timeout_s: float = _GLB_TIMEOUT_S,
) -> dict[str, bytes]:
    clean = str(scene_id or "").strip()
    if not clean:
        raise AssetServiceError("scene_id 不能为空")
    files: dict[str, bytes] = {"scene.json": await _get_bytes(f"/api/scenes/{clean}/scene.json", timeout_s=timeout_s)}
    for name in items:
        item = str(name or "").strip()
        if not item:
            continue
        files[f"items/{item}.glb"] = await _get_bytes(
            f"/api/scenes/{clean}/items/{item}.glb", timeout_s=timeout_s
        )
    return files


__all__ = [
    "available",
    "base_url",
    "cancel_asset_task",
    "fetch_asset_glb",
    "fetch_asset_preview",
    "fetch_scene_bundle",
    "generate_asset",
    "generate_scene",
    "get_asset_task",
    "submit_asset",
    "wait_asset",
]
