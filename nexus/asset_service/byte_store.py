"""字节存储端口与适配器：域内核只认 ByteStore 协议，不认具体存储实现。

- LocalByteStore：本地文件系统（离线构建/单测/无 wanxiang 节点），rel 为相对路径。
- WanxiangByteStore：舰队统一存储中台 wanxiang（生产），字节落 wanxiang、对外走签名 URL。

域元数据（资产池/可见性/owner/指纹）永远由 AssetStore 本地持有；本层只搬字节。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Protocol, runtime_checkable

from nexus.logging import get_logger
from nexus.storage import atomic_write_bytes
from nexus.wanxiang import WanxiangError, get_asset_gateway, get_wanxiang_client

logger = get_logger("nexus.asset_service")


class ByteStoreError(RuntimeError):
    """字节存储读/写/删失败。调用方决定降级，本层不静默吞错。"""


@runtime_checkable
class ByteStore(Protocol):
    async def put(self, key: str, data: bytes, *, mime: str) -> dict:
        ...

    async def get(self, rel: str) -> bytes:
        ...

    async def delete(self, rel: str, *, native_id: str = "") -> None:
        ...

    async def sign_url(self, rel: str, *, days: Optional[int] = None) -> Optional[str]:
        ...


class LocalByteStore:
    """本地字节适配器：rel 为相对 root 的路径，与历史 data/assets/<id>/<name> 布局一致。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, rel: str) -> Path:
        root = self.root.resolve()
        candidate = (root / rel).resolve()
        if candidate != root and root not in candidate.parents:
            raise ByteStoreError(f"非法资源标识: {rel}")
        return candidate

    async def put(self, key: str, data: bytes, *, mime: str) -> dict:
        path = self._path(key)
        atomic_write_bytes(path, data)
        return {"rel": key, "id": ""}

    async def get(self, rel: str) -> bytes:
        path = self._path(rel)
        if not path.is_file():
            raise ByteStoreError(f"文件不存在: {rel}")
        return path.read_bytes()

    async def delete(self, rel: str, *, native_id: str = "") -> None:
        self._path(rel).unlink(missing_ok=True)

    async def sign_url(self, rel: str, *, days: Optional[int] = None) -> Optional[str]:
        return None


class WanxiangByteStore:
    """wanxiang 适配器：字节经 AssetGateway 上传/回源，对外签发签名 URL（302 直取）。"""

    def __init__(self, app_name: str, *, user_id: str = "assets") -> None:
        self.app_name = app_name
        self.user_id = user_id
        self._gateway = get_asset_gateway(app_name)

    async def put(self, key: str, data: bytes, *, mime: str) -> dict:
        filename = key.rsplit("/", 1)[-1] or "file"
        try:
            meta = await get_wanxiang_client().upload(
                self.app_name, self.user_id, filename, data, mime, variants="binary"
            )
        except WanxiangError as exc:
            raise ByteStoreError(f"wanxiang 上传失败: {exc}") from exc
        rel = str(meta.get("rel") or "")
        if not rel:
            raise ByteStoreError("wanxiang 上传缺少 rel")
        return {"rel": rel, "id": str(meta.get("id") or "")}

    async def get(self, rel: str) -> bytes:
        try:
            return await self._gateway.read_bytes(rel)
        except Exception as exc:
            raise ByteStoreError(f"wanxiang 回源失败: {exc}") from exc

    async def delete(self, rel: str, *, native_id: str = "") -> None:
        asset_id = str(native_id or "").strip()
        if not asset_id:
            logger.warning("wanxiang delete skipped (no native_id) rel=%s", rel)
            return
        try:
            await get_wanxiang_client().delete(self.app_name, asset_id, user_id=self.user_id)
        except WanxiangError as exc:
            logger.warning("wanxiang delete failed id=%s: %s", asset_id, exc)

    async def sign_url(self, rel: str, *, days: Optional[int] = None) -> Optional[str]:
        try:
            data = await get_wanxiang_client().sign_urls(self.app_name, [rel], days)
        except WanxiangError as exc:
            raise ByteStoreError(f"wanxiang 签名失败: {exc}") from exc
        entry = data.get(rel) if isinstance(data, dict) else None
        return str(entry.get("url")) if isinstance(entry, dict) and entry.get("url") else None


__all__ = [
    "ByteStore",
    "ByteStoreError",
    "LocalByteStore",
    "WanxiangByteStore",
]
