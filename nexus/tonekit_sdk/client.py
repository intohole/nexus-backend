"""音潮 toneKit 音频 SDK：提交文字描述产出 BGM/SFX 异步任务，轮询取回 WAV。"""
from __future__ import annotations

import httpx

from nexus import kit_sdk_base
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
_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")

_SPEC = kit_sdk_base.KitSpec(
    noun="音频",
    env_var="TONEKIT_BASE_URL",
    discovery_name="toneKit",
    unavailable_exc=AudioServiceUnavailable,
    error_exc=AudioServiceError,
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


async def _get_bytes(path: str, timeout_s: float = _WAV_TIMEOUT_S) -> bytes:
    return await kit_sdk_base.get_bytes(httpx, base_url(), _SPEC, path, timeout_s=timeout_s)


def _error_detail(data: dict[str, object], code: int) -> str:
    return kit_sdk_base.error_detail(_SPEC, data, code)


def _check_wav(data: bytes) -> None:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AudioServiceError("音频 WAV 文件头非法")


def _parse_task(data: dict[str, object]) -> AudioTask:
    task_id, status = kit_sdk_base.task_header(_SPEC, data)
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


def _require_audio(task: AudioTask) -> None:
    if not task.asset_id:
        raise AudioServiceError("音频任务成功但缺少素材 id")


async def wait_music(
    task_id: str, *, timeout_s: float = 180.0, interval_s: float = _WAIT_INTERVAL_S,
) -> AudioTask:
    return await kit_sdk_base.wait_task(
        get_music_task,
        task_id,
        spec=_SPEC,
        timeout_s=timeout_s,
        interval_s=interval_s,
        failure_exc=AudioTaskFailed,
        timeout_exc=AudioTaskTimeout,
        on_ready=_require_audio,
    )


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
