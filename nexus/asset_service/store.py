"""AssetStore：素材资产域内核（一套），收归 imageKit/scultaKit/toneKit 复制的落盘与资产池治理。

职责边界（金字塔分层）：
- 域层（本模块）：资产元数据本地持有 + 资产池/可见性/owner/指纹/收藏/召回/淘汰治理。
- 字节层（ByteStore）：字节落 wanxiang 或本地，本模块只经端口调用，不认具体实现。

元数据模型：`<meta_root>/<id>/meta.json`（本地，域状态）；字节 artifacts 由 ByteStore 承载，
meta 内 `artifacts[name] = {name, filename, mime, rel, id}` 记录回取句柄。整库原子写走 nexus.storage。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nexus.asset_service.byte_store import ByteStore
from nexus.storage import atomic_write_text

META_NAME = "meta.json"
VIS_PUBLIC = "public"
VIS_PRIVATE = "private"
_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_OWNER_RE = re.compile(r"^[0-9a-zA-Z_-]{4,64}$")


@dataclass(frozen=True)
class ArtifactSpec:
    name: str
    filename: str
    mime: str


def _now_ms() -> int:
    return int(time.time() * 1000)


def _norm_owner(owner: str) -> str:
    text = str(owner or "").strip()
    return text if _OWNER_RE.fullmatch(text) else ""


def _norm_visibility(value: str) -> str:
    return VIS_PUBLIC if str(value or "").strip() == VIS_PUBLIC else VIS_PRIVATE


class AssetStore:
    def __init__(
        self,
        *,
        kind: str,
        meta_root: Path,
        byte_store: ByteStore,
        primary: ArtifactSpec,
        extras: tuple[ArtifactSpec, ...] = (),
        public_cap: int = 240,
        personal_cap: int = 120,
        max_assets: int = 5000,
        owners_visible: bool = True,
        now_fn: Callable[[], int] | None = None,
    ) -> None:
        self.kind = kind
        self.meta_root = Path(meta_root)
        self.meta_root.mkdir(parents=True, exist_ok=True)
        self.byte_store = byte_store
        self._specs: dict[str, ArtifactSpec] = {primary.name: primary}
        for spec in extras:
            self._specs[spec.name] = spec
        self.primary = primary
        self.public_cap = public_cap
        self.personal_cap = personal_cap
        self.max_assets = max_assets
        self.owners_visible = owners_visible
        self._now = now_fn or _now_ms

    def _dir(self, asset_id: str) -> Path | None:
        text = str(asset_id or "").strip().lower()
        if not _ID_RE.fullmatch(text):
            return None
        return self.meta_root / text

    def _read_meta(self, directory: Path) -> dict[str, object] | None:
        try:
            payload = json.loads((directory / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def _write_meta(self, directory: Path, meta: dict[str, object]) -> None:
        atomic_write_text(directory / META_NAME, json.dumps(meta, ensure_ascii=False))

    async def save(
        self,
        *,
        record: dict[str, object],
        artifacts: dict[str, bytes],
        owner: str = "",
        visibility: str = VIS_PRIVATE,
        source: str = "",
        fingerprint: str = "",
        asset_id: str = "",
    ) -> dict[str, object]:
        primary_bytes = artifacts.get(self.primary.name) or b""
        if not primary_bytes:
            raise ValueError(f"{self.kind} 主产物为空")
        clean_owner = _norm_owner(owner)
        clean_vis = _norm_visibility(visibility)
        fp = str(fingerprint or "").strip()[:64] or hashlib.sha1(primary_bytes).hexdigest()[:16]
        now = self._now()
        existing = self._dir(asset_id)
        reused = existing is not None and existing.is_dir() and (existing / META_NAME).is_file()
        prev: dict[str, object] = {}
        if reused:
            assert existing is not None
            prev = self._read_meta(existing) or {}
            if _norm_owner(str(prev.get("owner") or "")) not in ("", clean_owner):
                reused = False
        if reused:
            assert existing is not None
            new_id = existing.name
            directory = existing
            created_at = int(prev.get("created_at") or now)
        else:
            new_id = uuid.uuid4().hex[:16]
            directory = self.meta_root / new_id
            directory.mkdir(parents=True, exist_ok=True)
            created_at = now
        artifact_meta: dict[str, object] = {}
        for name, data in artifacts.items():
            spec = self._specs.get(name)
            if spec is None or not data:
                continue
            stored = await self.byte_store.put(f"{new_id}/{spec.filename}", data, mime=spec.mime)
            artifact_meta[name] = {
                "name": name,
                "filename": spec.filename,
                "mime": spec.mime,
                "rel": str(stored.get("rel") or ""),
                "id": str(stored.get("id") or ""),
            }
        meta: dict[str, object] = dict(record)
        meta.update(
            {
                "id": new_id,
                "created_at": created_at,
                "updated_at": now,
                "bytes": len(primary_bytes),
                "owner": clean_owner,
                "visibility": clean_vis,
                "source": str(source or record.get("source") or "")[:24],
                "fingerprint": fp,
                "artifacts": artifact_meta,
            }
        )
        meta.setdefault("kind", self.kind)
        self._write_meta(directory, meta)
        await self._prune()
        return meta

    def load_meta(self, asset_id: str) -> dict[str, object] | None:
        directory = self._dir(asset_id)
        return self._read_meta(directory) if directory is not None else None

    def load_many(self, ids: list[str]) -> list[dict[str, object]]:
        seen: set[str] = set()
        rows: list[dict[str, object]] = []
        for raw in ids or []:
            key = str(raw or "").strip().lower()
            if key in seen:
                continue
            seen.add(key)
            meta = self.load_meta(key)
            if meta is not None:
                rows.append(meta)
        return rows

    def iter_metas(self) -> list[dict[str, object]]:
        try:
            entries = [item for item in self.meta_root.iterdir() if (item / META_NAME).is_file()]
        except OSError:
            return []
        metas: list[dict[str, object]] = []
        for item in entries:
            meta = self._read_meta(item)
            if meta is not None:
                metas.append(meta)
        return metas

    def list_public(self, limit: int = 300) -> list[dict[str, object]]:
        rows = [m for m in self.iter_metas() if str(m.get("visibility") or "") == VIS_PUBLIC]
        rows.sort(key=lambda m: int(m.get("created_at") or 0), reverse=True)
        return rows[: max(1, int(limit or 300))]

    def list_recent(self, limit: int = 60) -> list[dict[str, object]]:
        rows = self.iter_metas()
        rows.sort(key=lambda m: int(m.get("created_at") or 0), reverse=True)
        return rows[: max(1, int(limit or 60))]

    def list_owner(self, owner: str, limit: int = 200) -> list[dict[str, object]]:
        key = _norm_owner(owner)
        if not key:
            return []
        rows = [m for m in self.iter_metas() if str(m.get("owner") or "") == key]
        rows.sort(key=lambda m: int(m.get("created_at") or 0), reverse=True)
        return rows[: max(1, int(limit or 200))]

    def find_fingerprint(
        self,
        fingerprint: str,
        *,
        owner: str | None = None,
        visibility: str | None = None,
    ) -> dict[str, object] | None:
        fp = str(fingerprint or "").strip()
        if not fp:
            return None
        key_owner = None if owner is None else _norm_owner(owner)
        for meta in self.iter_metas():
            if str(meta.get("fingerprint") or "") != fp:
                continue
            if key_owner is not None and str(meta.get("owner") or "") != key_owner:
                continue
            if visibility is not None and str(meta.get("visibility") or "") != visibility:
                continue
            return meta
        return None

    def _artifact(self, meta: dict[str, object], name: str) -> dict[str, object] | None:
        artifacts = meta.get("artifacts")
        if not isinstance(artifacts, dict):
            return None
        entry = artifacts.get(name)
        return entry if isinstance(entry, dict) else None

    def has_artifact(self, asset_id: str, name: str) -> bool:
        meta = self.load_meta(asset_id)
        return meta is not None and self._artifact(meta, name) is not None

    async def read(self, asset_id: str, name: str) -> bytes | None:
        meta = self.load_meta(asset_id)
        if meta is None:
            return None
        entry = self._artifact(meta, name)
        if entry is not None:
            rel = str(entry.get("rel") or "")
            if not rel:
                return None
            return await self.byte_store.get(rel)
        spec = self._specs.get(name)
        if spec is None:
            return None
        local = self.meta_root / asset_id / spec.filename
        if local.is_file():
            return local.read_bytes()
        return None

    async def sign_url(self, asset_id: str, name: str, *, days: int | None = None) -> str | None:
        meta = self.load_meta(asset_id)
        if meta is None:
            return None
        entry = self._artifact(meta, name)
        if entry is not None:
            rel = str(entry.get("rel") or "")
            if not rel:
                return None
            return await self.byte_store.sign_url(rel, days=days)
        return None

    async def delete(self, asset_id: str) -> bool:
        directory = self._dir(asset_id)
        if directory is None or not directory.is_dir():
            return False
        meta = self._read_meta(directory) or {}
        shutil.rmtree(directory, ignore_errors=True)
        removed = not directory.exists()
        if removed:
            await self._delete_bytes(meta)
        return removed

    async def _delete_bytes(self, meta: dict[str, object]) -> None:
        artifacts = meta.get("artifacts")
        if not isinstance(artifacts, dict):
            return
        for entry in artifacts.values():
            if not isinstance(entry, dict):
                continue
            rel = str(entry.get("rel") or "")
            if not rel:
                continue
            try:
                await self.byte_store.delete(rel, native_id=str(entry.get("id") or ""))
            except Exception:  # 字节删除 best-effort，元数据已删即对用户不可见
                pass

    async def copy_to_owner(self, asset_id: str, owner: str, *, source: str = "collect") -> dict[str, object] | None:
        meta = self.load_meta(asset_id)
        if meta is None:
            return None
        key = _norm_owner(owner)
        if not key:
            return None
        if str(meta.get("owner") or "") == key:
            return meta
        fp = str(meta.get("fingerprint") or "")
        if fp:
            dup = self.find_fingerprint(fp, owner=key, visibility=VIS_PRIVATE)
            if dup is not None:
                return dup
        artifacts: dict[str, bytes] = {}
        for spec_name in self._specs:
            data = await self.read(asset_id, spec_name)
            if data:
                artifacts[spec_name] = data
        if self.primary.name not in artifacts:
            return None
        record = {k: v for k, v in meta.items() if k not in {"id", "created_at", "updated_at", "owner", "visibility", "source", "fingerprint", "artifacts", "kind"}}
        return await self.save(
            record=record,
            artifacts=artifacts,
            owner=key,
            visibility=VIS_PRIVATE,
            source=source,
            fingerprint=fp,
        )

    def _ordered_by_created(self, items: list[Path]) -> list[tuple[int, Path]]:
        rows: list[tuple[int, Path]] = []
        for item in items:
            meta = self._read_meta(item)
            rows.append((int((meta or {}).get("created_at") or 0), item))
        rows.sort(key=lambda row: row[0])
        return rows

    async def _prune_bucket(self, cap: int, predicate: Callable[[dict[str, object]], bool]) -> None:
        try:
            items = [it for it in self.meta_root.iterdir() if (it / META_NAME).is_file()]
        except OSError:
            return
        bucket = [it for it in items if predicate(self._read_meta(it) or {})]
        if len(bucket) <= cap:
            return
        for _created, item in self._ordered_by_created(bucket)[: len(bucket) - cap]:
            meta = self._read_meta(item) or {}
            shutil.rmtree(item, ignore_errors=True)
            await self._delete_bytes(meta)

    async def _prune(self) -> None:
        try:
            items = [it for it in self.meta_root.iterdir() if (it / META_NAME).is_file()]
        except OSError:
            return
        if len(items) > self.max_assets:
            for _created, item in self._ordered_by_created(items)[: len(items) - self.max_assets]:
                meta = self._read_meta(item) or {}
                shutil.rmtree(item, ignore_errors=True)
                await self._delete_bytes(meta)
            items = [it for it in self.meta_root.iterdir() if (it / META_NAME).is_file()]
        await self._prune_bucket(self.public_cap, lambda m: str(m.get("visibility") or "") == VIS_PUBLIC)
        if not self.owners_visible:
            return
        owners = {str(m.get("owner") or "") for m in (self._read_meta(it) or {} for it in items)}
        for owner in owners:
            if not owner:
                continue
            await self._prune_bucket(
                self.personal_cap,
                lambda m, o=owner: str(m.get("owner") or "") == o
                and str(m.get("visibility") or "") != VIS_PUBLIC,
            )


__all__ = ["ArtifactSpec", "AssetStore", "META_NAME"]
