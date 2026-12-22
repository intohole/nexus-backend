"""scultaKit 素材 SDK 类型：只暴露语义素材结果，不泄露底层建模实现细节。"""
from __future__ import annotations

from dataclasses import dataclass, field


class AssetServiceError(RuntimeError):
    pass


class AssetServiceUnavailable(AssetServiceError):
    pass


class AssetTaskFailed(AssetServiceError):
    def __init__(self, message: str, status: str = "failed") -> None:
        super().__init__(message)
        self.status = status


class AssetTaskTimeout(AssetServiceError):
    pass


@dataclass(frozen=True)
class AssetAnnotation:
    text: str
    at: tuple[float, float, float]


@dataclass(frozen=True)
class AssetRef:
    asset_id: str
    title: str = ""
    summary: str = ""
    bytes: int = 0
    has_preview: bool = False
    glb_url: str = ""
    preview_url: str = ""
    share_url: str = ""
    annotations: tuple[AssetAnnotation, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class AssetTask:
    task_id: str
    status: str
    asset: AssetRef | None = None
    error: str = ""


@dataclass(frozen=True)
class AssetResult:
    task_id: str
    asset: AssetRef
    glb: bytes = b""


__all__ = [
    "AssetAnnotation",
    "AssetRef",
    "AssetResult",
    "AssetServiceError",
    "AssetServiceUnavailable",
    "AssetTask",
    "AssetTaskFailed",
    "AssetTaskTimeout",
]
