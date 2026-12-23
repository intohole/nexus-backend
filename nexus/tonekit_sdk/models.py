"""toneKit 音频素材 SDK 类型：语义化 BGM / SFX 结果，不泄露合成实现细节。"""
from __future__ import annotations

from dataclasses import dataclass


class AudioServiceError(RuntimeError):
    pass


class AudioServiceUnavailable(AudioServiceError):
    pass


class AudioTaskFailed(AudioServiceError):
    def __init__(self, message: str, status: str = "failed") -> None:
        super().__init__(message)
        self.status = status


class AudioTaskTimeout(AudioServiceError):
    pass


@dataclass(frozen=True)
class AudioTask:
    task_id: str
    status: str
    asset_id: str = ""
    duration_s: float = 0.0
    error: str = ""


@dataclass(frozen=True)
class AudioResult:
    task_id: str
    asset_id: str
    wav: bytes = b""
    duration_s: float = 0.0


__all__ = [
    "AudioResult",
    "AudioServiceError",
    "AudioServiceUnavailable",
    "AudioTask",
    "AudioTaskFailed",
    "AudioTaskTimeout",
]
