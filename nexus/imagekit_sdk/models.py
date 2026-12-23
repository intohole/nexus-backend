"""画材 imageKit 素材 SDK 类型：只暴露语义素材结果，不泄露底层出图实现细节。"""
from __future__ import annotations

from dataclasses import dataclass


class ImageAssetServiceError(RuntimeError):
    pass


class ImageAssetServiceUnavailable(ImageAssetServiceError):
    pass


class ImageAssetTaskFailed(ImageAssetServiceError):
    def __init__(self, message: str, status: str = "failed") -> None:
        super().__init__(message)
        self.status = status


class ImageAssetTaskTimeout(ImageAssetServiceError):
    pass


@dataclass(frozen=True)
class ImageRef:
    asset_id: str
    title: str = ""
    profile: str = ""
    width: int = 0
    height: int = 0
    bytes: int = 0
    has_thumb: bool = False
    image_url: str = ""
    thumb_url: str = ""
    share_url: str = ""


@dataclass(frozen=True)
class ImageTask:
    task_id: str
    status: str
    image: ImageRef | None = None
    error: str = ""


@dataclass(frozen=True)
class ImageResult:
    task_id: str
    image: ImageRef
    png: bytes = b""


__all__ = [
    "ImageAssetServiceError",
    "ImageAssetServiceUnavailable",
    "ImageAssetTaskFailed",
    "ImageAssetTaskTimeout",
    "ImageRef",
    "ImageResult",
    "ImageTask",
]
