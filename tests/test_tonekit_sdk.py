from __future__ import annotations

import asyncio
import struct

import pytest

from nexus.imagekit_sdk import client as image_client
from nexus.scultakit_sdk import client as sculta_client
from nexus.tonekit_sdk import client
from nexus.tonekit_sdk.models import (
    AudioServiceError,
    AudioTask,
    AudioTaskFailed,
    AudioTaskTimeout,
)


def _fake_wav(size: int = 128) -> bytes:
    data_size = max(0, size - 44)
    header = b"RIFF" + struct.pack("<I", 36 + data_size) + b"WAVE"
    header += b"fmt " + struct.pack("<I", 16)
    header += struct.pack("<HHIIHH", 1, 1, 44100, 88200, 2, 16)
    header += b"data" + struct.pack("<I", data_size)
    return header + b"\x00" * data_size


def test_status_vocabulary_parity_across_kit_sdks() -> None:
    canonical = {"queued", "running", "succeeded", "failed", "cancelled"}
    for mod in (client, image_client, sculta_client):
        assert set(mod._SPEC.statuses) == canonical, mod.__name__


def test_submit_accepts_queued(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_request(
        method: str, path: str, *, payload: dict[str, object] | None = None,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, object]]:
        assert (method, path) == ("POST", "/api/audio/tasks")
        return 202, {"task_id": "t1", "status": "queued", "result": None, "error": ""}

    monkeypatch.setattr(client, "_request", fake_request)
    task = asyncio.run(client.submit_music("8bit adventure", kind="bgm", bars=4))
    assert task.task_id == "t1" and task.status == "queued"


def test_wait_queued_running_succeeded(monkeypatch: pytest.MonkeyPatch) -> None:
    sequence = [
        AudioTask(task_id="t1", status="queued"),
        AudioTask(task_id="t1", status="running"),
        AudioTask(task_id="t1", status="succeeded", asset_id="a1", duration_s=6.4),
    ]

    async def fake_get(task_id: str, *, timeout_s: float = 10.0) -> AudioTask:
        return sequence.pop(0)

    monkeypatch.setattr(client, "get_music_task", fake_get)
    done = asyncio.run(client.wait_music("t1", interval_s=0.01, timeout_s=1.0))
    assert done.status == "succeeded" and done.asset_id == "a1"


def test_wait_failed_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failed_get(task_id: str, *, timeout_s: float = 10.0) -> AudioTask:
        return AudioTask(task_id=task_id, status="failed", error="合成失败")

    monkeypatch.setattr(client, "get_music_task", failed_get)
    with pytest.raises(AudioTaskFailed):
        asyncio.run(client.wait_music("t1", interval_s=0.01, timeout_s=1.0))

    async def running_get(task_id: str, *, timeout_s: float = 10.0) -> AudioTask:
        return AudioTask(task_id=task_id, status="running")

    monkeypatch.setattr(client, "get_music_task", running_get)
    with pytest.raises(AudioTaskTimeout):
        asyncio.run(client.wait_music("t1", interval_s=0.01, timeout_s=0.05))


def test_fetch_validates_wav(monkeypatch: pytest.MonkeyPatch) -> None:
    async def good_bytes(path: str, timeout_s: float = 30.0) -> bytes:
        assert path == "/api/assets/a1/audio"
        return _fake_wav()

    monkeypatch.setattr(client, "_get_bytes", good_bytes)
    assert asyncio.run(client.fetch_audio("a1"))[:4] == b"RIFF"

    async def bad_bytes(path: str, timeout_s: float = 30.0) -> bytes:
        return b"NOPE"

    monkeypatch.setattr(client, "_get_bytes", bad_bytes)
    with pytest.raises(AudioServiceError):
        asyncio.run(client.fetch_audio("a1"))


def test_generate_combines_queued_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_submit(description: str, **kwargs: object) -> AudioTask:
        assert description == "8bit"
        return AudioTask(task_id="t1", status="queued")

    async def fake_wait(task_id: str, **kwargs: object) -> AudioTask:
        return AudioTask(task_id=task_id, status="succeeded", asset_id="a1", duration_s=6.4)

    async def fake_fetch(asset_id: str, **kwargs: object) -> bytes:
        assert asset_id == "a1"
        return _fake_wav()

    monkeypatch.setattr(client, "submit_music", fake_submit)
    monkeypatch.setattr(client, "wait_music", fake_wait)
    monkeypatch.setattr(client, "fetch_audio", fake_fetch)
    result = asyncio.run(client.generate_music("8bit", kind="bgm", bars=4, timeout_s=1.0))
    assert result.wav[:4] == b"RIFF" and result.asset_id == "a1"
