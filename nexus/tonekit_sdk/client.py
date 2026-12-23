"""音潮 toneKit 音频 SDK：提交文字描述产出 BGM/SFX 异步任务，轮询取回 WAV。"""
from __future__ import annotations

import asyncio
import os

import httpx

from nexus.discovery import resolve_cached
from nexus.tonekit_sdk.models import (
    AudioResult,
    AudioServiceError,
    AudioServiceUnavailable,
    AudioTask,
    AudioTaskFailed,
    AudioTaskTimeout,
)

_DEFAULT_TIMEOUT_S = 10.0
_WAV_TIMEOUT_S = 30.0
_WAIT_INTERVAL_S = 0.6
_STATUSES = ("running", "succeeded", "failed", "cancelled")


def base_url() -> str:
    env = os.environ.get("TONEKIT_BASE_URL", "").strip().rstrip("/")
    if env:
        return env
    try:
        return resolve_cached("toneKit").rstrip("/")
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
        raise AudioServiceUnavailable("音频服务地址不可用")
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            if method == "GET":
                response = await client.get(f"{url}{path}")
            else:
                response = await client.post(f"{url}{path}", json=payload or {})
            body: object = response.json() if response.content else {}
    except httpx.HTTPError as exc:
        raise AudioServiceUnavailable(f"音频服务不可达：{type(exc).__name__}") from exc
    return response.status_code, body if isinstance(body, dict) else {}


async def _get_bytes(path: str, timeout_s: float = _WAV_TIMEOUT_S) -> bytes:
    url = base_url()
    if not url:
        raise AudioServiceUnavailable("音频服务地址不可用")
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            response = await client.get(f"{url}{path}")
    except httpx.HTTPError as exc:
        raise AudioServiceUnavailable(f"音频服务不可达：{type(exc).__name__}") from exc
    if response.status_code == 404:
        raise AudioServiceError("音频不存在或已过期")
    if response.status_code != 200:
        raise AudioServiceError(f"音频服务返回 HTTP {response.status_code}")
    return response.content


def _error_detail(data: dict[str, object], code: int) -> str:
    detail = data.get("detail")
    if detail:
        return str(detail)
    return f"音频服务返回 HTTP {code}"


def _check_wav(data: bytes) -> None:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AudioServiceError("音频 WAV 文件头非法")


def _parse_task(data: dict[str, object]) -> AudioTask:
    task_id = str(data.get("task_id") or "").strip()
    if not task_id:
        raise AudioServiceError("音频服务响应缺少 task_id")
    status = str(data.get("status") or "").strip()
    if status not in _STATUSES:
        raise AudioServiceError(f"音频服务响应状态异常：{status[:40]}")
    asset_id = ""
    duration_s = 0.0
    result = data.get("result")
    if isinstance(result, dict):
        asset_id = str(result.get("asset_id") or "")
        try:
            duration_s = float(result.get("duration_s") or 0.0)
        except (TypeError, ValueError):
            duration_s = 0.0
    return AudioTask(
        task_id=task_id,
        status=status,
        asset_id=asset_id,
        duration_s=duration_s,
        error=str(data.get("error") or ""),
    )


def _payload(
    description: str,
    *,
    kind: str,
    mood: str,
    scenario: str,
    bars: int,
    intensity: int,
    sfx: str,
) -> dict[str, object]:
    payload: dict[str, object] = {"prompt": str(description or "").strip(), "kind": kind}
    if kind == "sfx":
        payload["sfx"] = sfx
    else:
        if mood:
            payload["mood"] = mood
        if scenario:
            payload["scenario"] = scenario
        if bars > 0:
            payload["bars"] = int(bars)
        if 0 <= intensity <= 2:
            payload["intensity"] = int(intensity)
    return payload


async def submit_music(
    description: str,
    *,
    kind: str = "bgm",
    mood: str = "",
    scenario: str = "",
    bars: int = 0,
    intensity: int = -1,
    sfx: str = "",
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> AudioTask:
    if not str(description or "").strip() and kind != "sfx":
        raise AudioServiceError("音频描述不能为空")
    payload = _payload(description, kind=kind, mood=mood, scenario=scenario,
                       bars=bars, intensity=intensity, sfx=sfx)
    code, data = await _request("POST", "/api/audio/tasks", payload=payload, timeout_s=timeout_s)
    if code == 429:
        raise AudioServiceUnavailable(_error_detail(data, code))
    if code not in (200, 202):
        raise AudioServiceError(_error_detail(data, code))
    return _parse_task(data)


async def get_music_task(task_id: str, *, timeout_s: float = _DEFAULT_TIMEOUT_S) -> AudioTask:
    clean = str(task_id or "").strip()
    if not clean:
        raise AudioServiceError("task_id 不能为空")
    code, data = await _request("GET", f"/api/audio/tasks/{clean}", timeout_s=timeout_s)
    if code == 404:
        raise AudioServiceError("音频任务不存在或已过期")
    if code != 200:
        raise AudioServiceError(_error_detail(data, code))
    return _parse_task(data)


async def wait_music(
    task_id: str, *, timeout_s: float = 180.0, interval_s: float = _WAIT_INTERVAL_S,
) -> AudioTask:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout_s))
    interval = max(0.05, float(interval_s))
    while True:
        task = await get_music_task(task_id)
        if task.status == "succeeded":
            if not task.asset_id:
                raise AudioServiceError("音频任务成功但缺少素材 id")
            return task
        if task.status in ("failed", "cancelled"):
            message = task.error or ("任务已取消" if task.status == "cancelled" else "音频生成失败")
            raise AudioTaskFailed(message, task.status)
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AudioTaskTimeout(f"等待音频任务超时（{timeout_s:.0f}s）")
        await asyncio.sleep(min(interval, remaining))


async def fetch_audio(asset_id: str, *, timeout_s: float = _WAV_TIMEOUT_S) -> bytes:
    clean = str(asset_id or "").strip()
    if not clean:
        raise AudioServiceError("asset_id 不能为空")
    data = await _get_bytes(f"/api/assets/{clean}/audio", timeout_s=timeout_s)
    _check_wav(data)
    return data


async def generate_music(
    description: str,
    *,
    kind: str = "bgm",
    mood: str = "",
    scenario: str = "",
    bars: int = 0,
    intensity: int = -1,
    sfx: str = "",
    timeout_s: float = 180.0,
    interval_s: float = _WAIT_INTERVAL_S,
) -> AudioResult:
    task = await submit_music(description, kind=kind, mood=mood, scenario=scenario,
                              bars=bars, intensity=intensity, sfx=sfx)
    done = await wait_music(task.task_id, timeout_s=timeout_s, interval_s=interval_s)
    wav = await fetch_audio(done.asset_id)
    return AudioResult(task_id=done.task_id, asset_id=done.asset_id, wav=wav,
                       duration_s=done.duration_s)


async def generate_sfx(
    description: str,
    *,
    sfx: str = "",
    timeout_s: float = 120.0,
    interval_s: float = _WAIT_INTERVAL_S,
) -> AudioResult:
    return await generate_music(description, kind="sfx", sfx=sfx,
                                timeout_s=timeout_s, interval_s=interval_s)


__all__ = [
    "available",
    "base_url",
    "fetch_audio",
    "generate_music",
    "generate_sfx",
    "get_music_task",
    "submit_music",
    "wait_music",
]
