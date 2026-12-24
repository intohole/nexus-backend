from __future__ import annotations

import asyncio
import base64
import struct

import pytest

from nexus.scultakit_sdk import client
from nexus.scultakit_sdk.models import (
    AssetRef,
    AssetServiceError,
    AssetServiceUnavailable,
    AssetTask,
    AssetTaskFailed,
    AssetTaskTimeout,
)


def _glb(size: int = 300) -> bytes:
    return b"glTF" + struct.pack("<II", 2, size) + b"x" * (size - 12)


def _asset_payload() -> dict[str, object]:
    return {
        "id": "abcdef0123456789",
        "title": "正六棱柱",
        "summary": "正六棱柱教学模型",
        "bytes": 300,
        "has_preview": True,
        "glb_url": "/api/assets/abcdef0123456789/glb",
        "preview_url": "/api/assets/abcdef0123456789/preview.png",
        "share_url": "https://example.test/?asset=abcdef0123456789",
        "annotations": [
            {"text": "底面", "at": [0.0, -0.5, 0.0]},
            {"text": "侧棱", "at": [0.5, 0.0, 0.5]},
        ],
    }


def test_base_url_env_and_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCULTAKIT_BASE_URL", "http://env.test:8090/")
    assert client.base_url() == "http://env.test:8090"
    assert client.available() is True
    monkeypatch.delenv("SCULTAKIT_BASE_URL", raising=False)
    monkeypatch.setattr(
        client, "resolve_cached",
        lambda name: "http://10.100.0.3:8090" if name == "scultaKit" else "",
    )
    assert client.base_url() == "http://10.100.0.3:8090"
    monkeypatch.setattr(client, "resolve_cached", lambda name: "")
    assert client.base_url() == ""
    assert client.available() is False


def test_submit_requires_description_or_image() -> None:
    with pytest.raises(AssetServiceError):
        asyncio.run(client.submit_asset("   "))


def test_submit_unavailable_when_no_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "base_url", lambda: "")
    with pytest.raises(AssetServiceUnavailable):
        asyncio.run(client.submit_asset("红色跑车"))


def test_submit_asset_posts_payload_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, dict[str, object] | None]] = []

    async def fake_request(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        calls.append((method, path, payload))
        return 202, {"task_id": "t123", "status": "queued", "asset": None, "error": ""}

    monkeypatch.setattr(client, "_request", fake_request)
    task = asyncio.run(client.submit_asset(
        "红色跑车", title="跑车", client_request_id="req-1",
    ))
    assert task.task_id == "t123" and task.status == "queued" and task.asset is None
    assert calls[0] == (
        "POST", "/api/assets/tasks",
        {"description": "红色跑车", "title": "跑车", "client_request_id": "req-1"},
    )


def test_submit_busy_maps_to_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_request(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        return 429, {"detail": "素材生成队列繁忙，请稍后重试"}

    monkeypatch.setattr(client, "_request", fake_request)
    with pytest.raises(AssetServiceUnavailable) as exc:
        asyncio.run(client.submit_asset("长任务"))
    assert "繁忙" in str(exc.value)


def test_parse_task_rejects_bad_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    async def missing_id(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        return 200, {"status": "queued"}

    monkeypatch.setattr(client, "_request", missing_id)
    with pytest.raises(AssetServiceError):
        asyncio.run(client.get_asset_task("t1"))

    async def bad_status(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        return 200, {"task_id": "t1", "status": "weird"}

    monkeypatch.setattr(client, "_request", bad_status)
    with pytest.raises(AssetServiceError):
        asyncio.run(client.get_asset_task("t1"))


def test_wait_asset_parses_annotations_until_succeeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sequence = [
        AssetTask(task_id="t1", status="running"),
        AssetTask(
            task_id="t1", status="succeeded",
            asset=client._parse_asset(_asset_payload()),
        ),
    ]

    async def fake_get(task_id: str, *, timeout_s: float = 10.0) -> AssetTask:
        return sequence.pop(0)

    monkeypatch.setattr(client, "get_asset_task", fake_get)
    task = asyncio.run(client.wait_asset("t1", interval_s=0.05, timeout_s=1.0))
    assert task.status == "succeeded"
    assert task.asset is not None
    assert task.asset.asset_id == "abcdef0123456789"
    assert [item.text for item in task.asset.annotations] == ["底面", "侧棱"]
    assert task.asset.annotations[1].at == (0.5, 0.0, 0.5)


def test_wait_asset_failed_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failed_get(task_id: str, *, timeout_s: float = 10.0) -> AssetTask:
        return AssetTask(task_id=task_id, status="failed", error="模型几何校验未通过")

    monkeypatch.setattr(client, "get_asset_task", failed_get)
    with pytest.raises(AssetTaskFailed) as exc:
        asyncio.run(client.wait_asset("t1", interval_s=0.05, timeout_s=1.0))
    assert exc.value.status == "failed"
    assert "几何校验" in str(exc.value)

    async def running_get(task_id: str, *, timeout_s: float = 10.0) -> AssetTask:
        return AssetTask(task_id=task_id, status="running")

    monkeypatch.setattr(client, "get_asset_task", running_get)
    with pytest.raises(AssetTaskTimeout):
        asyncio.run(client.wait_asset("t1", interval_s=0.05, timeout_s=0.05))


def test_fetch_asset_glb_validates_integrity(monkeypatch: pytest.MonkeyPatch) -> None:
    async def good_bytes(path: str, timeout_s: float = 30.0) -> bytes:
        assert path == "/api/assets/abc/glb"
        return _glb()

    monkeypatch.setattr(client, "_get_bytes", good_bytes)
    assert asyncio.run(client.fetch_asset_glb("abc")) == _glb()

    async def truncated(path: str, timeout_s: float = 30.0) -> bytes:
        return b"glTF" + struct.pack("<II", 2, 4096) + b"x" * 288

    monkeypatch.setattr(client, "_get_bytes", truncated)
    with pytest.raises(AssetServiceError) as exc:
        asyncio.run(client.fetch_asset_glb("abc"))
    assert "长度字段" in str(exc.value)

    async def bad_magic(path: str, timeout_s: float = 30.0) -> bytes:
        return b"OBJ " + b"x" * 300

    monkeypatch.setattr(client, "_get_bytes", bad_magic)
    with pytest.raises(AssetServiceError):
        asyncio.run(client.fetch_asset_glb("abc"))


def test_generate_asset_combines_submit_wait_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = AssetRef(asset_id="a1", title="木箱", bytes=300)

    async def fake_submit(description: str, **kwargs: object) -> AssetTask:
        assert description == "木箱"
        return AssetTask(task_id="t1", status="queued")

    async def fake_wait(task_id: str, **kwargs: object) -> AssetTask:
        return AssetTask(task_id=task_id, status="succeeded", asset=asset)

    async def fake_fetch(asset_id: str, **kwargs: object) -> bytes:
        assert asset_id == "a1"
        return _glb()

    monkeypatch.setattr(client, "submit_asset", fake_submit)
    monkeypatch.setattr(client, "wait_asset", fake_wait)
    monkeypatch.setattr(client, "fetch_asset_glb", fake_fetch)
    result = asyncio.run(client.generate_asset("木箱", timeout_s=1.0))
    assert result.task_id == "t1"
    assert result.asset.asset_id == "a1"
    assert result.glb == _glb()


def test_cancel_asset_task(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_request(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        assert (method, path) == ("POST", "/api/assets/tasks/t1/cancel")
        return 200, {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    assert asyncio.run(client.cancel_asset_task("t1")) is True


def test_parse_asset_accepts_missing_optional_fields() -> None:
    asset = client._parse_asset({"id": "a1"})
    assert asset is not None
    assert asset.asset_id == "a1" and asset.annotations == ()
    assert client._parse_asset({"title": "x"}) is None
    assert base64.b64encode(_glb()).decode()


def _transport_factory(handler):
    import httpx

    real = httpx.AsyncClient

    def factory(*args: object, **kwargs: object):
        kwargs.setdefault("transport", httpx.MockTransport(handler))
        return real(*args, **kwargs)

    return factory


def test_get_bytes_follows_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.setenv("SCULTAKIT_BASE_URL", "http://svc.test")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/api/assets/a1/glb":
            return httpx.Response(307, headers={"location": "/real/a1.glb"})
        if request.url.path == "/real/a1.glb":
            return httpx.Response(200, content=_glb())
        return httpx.Response(404)

    monkeypatch.setattr(client.httpx, "AsyncClient", _transport_factory(handler))
    data = asyncio.run(client.fetch_asset_glb("a1"))
    assert data == _glb()
    assert "/real/a1.glb" in seen


def test_request_follows_redirect_preserves_post(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.setenv("SCULTAKIT_BASE_URL", "http://svc.test")
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path == "/api/assets/tasks":
            return httpx.Response(307, headers={"location": "/api/tasks"})
        if request.url.path == "/api/tasks":
            return httpx.Response(
                202, json={"task_id": "t9", "status": "queued", "asset": None, "error": ""})
        return httpx.Response(404)

    monkeypatch.setattr(client.httpx, "AsyncClient", _transport_factory(handler))
    task = asyncio.run(client.submit_asset("木箱"))
    assert task.task_id == "t9" and task.status == "queued"
    assert ("POST", "/api/tasks") in seen
