"""素材资产域内核：资产池/可见性/owner/指纹/收藏/召回收归，字节委托 ByteStore（wanxiang/本地）。

消费方（imageKit/scultaKit/toneKit）只保留各自的产物生成腿与前端工坊，
资产存储与池治理走本内核一份，禁止再各写一套 image_store/asset_store。
"""
from __future__ import annotations

from nexus.asset_service.byte_store import (
    ByteStore,
    ByteStoreError,
    LocalByteStore,
    WanxiangByteStore,
)
from nexus.asset_service.recall import MAX_TOPK, recall, score_text
from nexus.asset_service.store import META_NAME, ArtifactSpec, AssetStore

__all__ = [
    "ArtifactSpec",
    "AssetStore",
    "ByteStore",
    "ByteStoreError",
    "LocalByteStore",
    "MAX_TOPK",
    "META_NAME",
    "WanxiangByteStore",
    "recall",
    "score_text",
]
