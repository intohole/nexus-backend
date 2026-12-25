from __future__ import annotations

import asyncio
import struct

import pytest

from nexus.imagekit_sdk import client
from nexus.imagekit_sdk.models import (
    ImageAssetServiceError,
    ImageAssetTaskFailed,
    ImageAssetTaskTimeout,
    ImageRef,
    ImageTask,
)


def _fake_png(size: int = 512, width: int = 64, height: int = 64) -> bytes:
    head = b"\x89PNG\r\n\x1a\n"
    ihdr = (
        struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", width, height)
        + bytes([8, 6, 0, 0, 0])
        + struct.pack(">I", 0)
    )
    body = head + ihdr
    return body + b"\x00" * (size - len(body))


def test_base_url_env_and_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGEKIT_BASE_URL", "http://env.test:8090/")
    assert client.base_url() == "http://env.test:8090"
    assert client.available() is True
    monkeypatch.delenv("IMAGEKIT_BASE_URL", raising=False)
    monkeypatch.setattr(
        client, "resolve_cached",
        lambda name: "http://10.100.0.5:8100" if name == "imageKit" else "",
    )
    assert client.base_url() == "http://10.100.0.5:8100"
    monkeypatch.setattr(client, "resolve_cached", lambda name: "")
    assert client.base_url() == ""
    assert client.available() is False


def test_base_url_prefers_discovery_over_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGEKIT_BASE_URL", "http://env-old:8090")
    monkeypatch.setattr(client, "resolve_cached", lambda name: "http://live:8016" if name == "imageKit" else "")
    assert client.base_url() == "http://live:8016"


def test_check_png_positive_and_negative() -> None:
    client._check_png(_fake_png())
    with pytest.raises(ImageAssetServiceError):
        client._check_png(b"\x89PNG\r\n\x1a\n")
    with pytest.raises(ImageAssetServiceError):
        client._check_png(b"\x00" * 512)
    with pytest.raises(ImageAssetServiceError):
        client._check_png(_fake_png(width=0))
    with pytest.raises(ImageAssetServiceError):
        client._check_png(_fake_png(size=64))


def test_submit_parses_task_and_posts_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, dict[str, object] | None]] = []

    async def fake_request(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        calls.append((method, path, payload))
        return 202, {"task_id": "t123", "status": "queued", "asset": None, "error": ""}

    monkeypatch.setattr(client, "_request", fake_request)
    task = asyncio.run(client.submit_image(
        "红色方块", title="方块", profile="scene", params={"style": "像素"},
    ))
    assert task.task_id == "t123" and task.status == "queued" and task.image is None
    method, path, payload = calls[0]
    assert (method, path) == ("POST", "/api/images/tasks")
    assert payload is not None
    assert payload["profile"] == "scene" and payload["params"] == {"style": "像素"}


def test_submit_busy_maps_to_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_request(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        return 429, {"detail": "素材生成队列繁忙，请稍后重试"}

    monkeypatch.setattr(client, "_request", fake_request)
    with pytest.raises(client.ImageAssetServiceUnavailable):
        asyncio.run(client.submit_image("长任务"))


def test_wait_image_succeeded(monkeypatch: pytest.MonkeyPatch) -> None:
    sequence = [
        ImageTask(task_id="t1", status="running"),
        ImageTask(task_id="t1", status="succeeded", image=ImageRef(asset_id="a1", title="方块")),
    ]

    async def fake_get(task_id: str, *, timeout_s: float = 10.0) -> ImageTask:
        return sequence.pop(0)

    monkeypatch.setattr(client, "get_image_task", fake_get)
    task = asyncio.run(client.wait_image("t1", interval_s=0.05, timeout_s=1.0))
    assert task.status == "succeeded"
    assert task.image is not None and task.image.asset_id == "a1"


def test_wait_image_failed_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failed_get(task_id: str, *, timeout_s: float = 10.0) -> ImageTask:
        return ImageTask(task_id=task_id, status="failed", error="出图失败")

    monkeypatch.setattr(client, "get_image_task", failed_get)
    with pytest.raises(ImageAssetTaskFailed) as exc:
        asyncio.run(client.wait_image("t1", interval_s=0.05, timeout_s=1.0))
    assert exc.value.status == "failed"
    assert "出图失败" in str(exc.value)

    async def running_get(task_id: str, *, timeout_s: float = 10.0) -> ImageTask:
        return ImageTask(task_id=task_id, status="running")

    monkeypatch.setattr(client, "get_image_task", running_get)
    with pytest.raises(ImageAssetTaskTimeout):
        asyncio.run(client.wait_image("t1", interval_s=0.05, timeout_s=0.05))


def test_fetch_image_validates_png(monkeypatch: pytest.MonkeyPatch) -> None:
    async def good_bytes(path: str, timeout_s: float = 30.0) -> bytes:
        assert path == "/api/images/a1/image.png"
        return _fake_png()

    monkeypatch.setattr(client, "_get_bytes", good_bytes)
    assert asyncio.run(client.fetch_image("a1")) == _fake_png()

    async def bad_bytes(path: str, timeout_s: float = 30.0) -> bytes:
        return b"\x89PNG\r\n\x1a\n"

    monkeypatch.setattr(client, "_get_bytes", bad_bytes)
    with pytest.raises(ImageAssetServiceError):
        asyncio.run(client.fetch_image("a1"))


def test_generate_image_combines_submit_wait_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_submit(description: str, **kwargs: object) -> ImageTask:
        assert description == "方块"
        return ImageTask(task_id="t1", status="queued")

    async def fake_wait(task_id: str, **kwargs: object) -> ImageTask:
        return ImageTask(task_id=task_id, status="succeeded", image=ImageRef(asset_id="a1"))

    async def fake_fetch(asset_id: str, **kwargs: object) -> bytes:
        assert asset_id == "a1"
        return _fake_png()

    monkeypatch.setattr(client, "submit_image", fake_submit)
    monkeypatch.setattr(client, "wait_image", fake_wait)
    monkeypatch.setattr(client, "fetch_image", fake_fetch)
    result = asyncio.run(client.generate_image("方块", timeout_s=1.0))
    assert result.task_id == "t1"
    assert result.image.asset_id == "a1"
    assert result.png == _fake_png()


def test_cancel_image_task(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_request(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        assert (method, path) == ("POST", "/api/images/tasks/t1/cancel")
        return 200, {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    assert asyncio.run(client.cancel_image_task("t1")) is True
