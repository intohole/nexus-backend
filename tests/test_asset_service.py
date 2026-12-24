"""nexus.asset_service 域内核契约守底。

域行为用 LocalByteStore（真实文件字节，非 mock 业务数据）验证；
wanxiang 适配器用 httpx.MockTransport 钉 HTTP 契约（官方测试位，同 test_wanxiang_*）。
"""
from __future__ import annotations

import httpx
import pytest

import nexus.asset_service.byte_store as bs
import nexus.trace as trace_mod
import nexus.wanxiang as wx
from nexus.asset_service import ArtifactSpec, AssetStore, LocalByteStore, WanxiangByteStore


def _local_store(tmp_path) -> AssetStore:
    return AssetStore(
        kind="image",
        meta_root=tmp_path / "assets",
        byte_store=LocalByteStore(tmp_path / "assets"),
        primary=ArtifactSpec("primary", "image.png", "image/png"),
        extras=(ArtifactSpec("thumb", "thumb.png", "image/png"),),
        public_cap=2,
        personal_cap=2,
    )


async def _save(store: AssetStore, **over):
    base = dict(
        record={"title": "方块", "prompt": "红色方块", "profile": "subject"},
        artifacts={"primary": b"PNG-PRIMARY", "thumb": b"PNG-THUMB"},
        visibility="public",
    )
    base.update(over)
    return await store.save(**base)


@pytest.mark.asyncio
async def test_save_persists_meta_and_artifacts(tmp_path):
    store = _local_store(tmp_path)
    meta = await _save(store)
    asset_id = str(meta["id"])
    assert len(asset_id) == 16
    assert meta["kind"] == "image" and meta["bytes"] == len(b"PNG-PRIMARY")
    loaded = store.load_meta(asset_id)
    assert loaded is not None and loaded["title"] == "方块"
    assert store.has_artifact(asset_id, "thumb") is True
    assert await store.read(asset_id, "primary") == b"PNG-PRIMARY"
    assert await store.read(asset_id, "thumb") == b"PNG-THUMB"


@pytest.mark.asyncio
async def test_empty_primary_rejected(tmp_path):
    store = _local_store(tmp_path)
    with pytest.raises(ValueError):
        await _save(store, artifacts={"primary": b"", "thumb": b"x"})


@pytest.mark.asyncio
async def test_list_public_and_owner_and_fingerprint(tmp_path):
    store = _local_store(tmp_path)
    await _save(store, fingerprint="fp1", record={"prompt": "甲"}, visibility="public")
    await _save(store, fingerprint="fp2", record={"prompt": "乙"}, owner="ownerAAAA", visibility="private")
    assert len(store.list_public()) == 1
    assert [m["prompt"] for m in store.list_owner("ownerAAAA")] == ["乙"]
    assert store.find_fingerprint("fp1", visibility="public") is not None
    assert store.find_fingerprint("fp2", visibility="public") is None
    assert store.find_fingerprint("") is None


@pytest.mark.asyncio
async def test_copy_to_owner_dedups(tmp_path):
    store = _local_store(tmp_path)
    pub = await _save(store, fingerprint="fpcopy")
    first = await store.copy_to_owner(str(pub["id"]), "ownerCCCC")
    again = await store.copy_to_owner(str(pub["id"]), "ownerCCCC")
    assert first is not None and first["owner"] == "ownerCCCC" and first["visibility"] == "private"
    assert first["id"] != pub["id"]
    assert again is not None and again["id"] == first["id"]
    assert len(store.list_owner("ownerCCCC")) == 1
    assert await store.read(str(first["id"]), "primary") == b"PNG-PRIMARY"


@pytest.mark.asyncio
async def test_delete_removes_meta_and_artifacts(tmp_path):
    store = _local_store(tmp_path)
    meta = await _save(store)
    asset_id = str(meta["id"])
    assert await store.delete(asset_id) is True
    assert store.load_meta(asset_id) is None
    assert await store.read(asset_id, "primary") is None
    assert await store.delete(asset_id) is False


@pytest.mark.asyncio
async def test_prune_public_cap_evicts_oldest(tmp_path):
    store = _local_store(tmp_path)
    await _save(store, record={"prompt": "a"})
    await _save(store, record={"prompt": "b"})
    await _save(store, record={"prompt": "c"})
    assert len(store.list_public()) == 2


@pytest.fixture()
def wx_env(monkeypatch):
    async def _fake_token() -> str:
        return "tok"

    monkeypatch.setattr(wx, "get_service_token", _fake_token)
    monkeypatch.setattr(wx, "get_wanxiang_base_url", lambda: "http://wx.test")
    monkeypatch.setattr(wx, "outbound_headers", lambda extra=None: {})
    monkeypatch.setattr(trace_mod, "outbound_headers", lambda extra=None: {})
    return monkeypatch


@pytest.mark.asyncio
async def test_wanxiang_put_get_sign_delete_contract(wx_env, monkeypatch):
    calls: dict[str, int] = {"upload": 0, "sign": 0, "serve": 0, "delete": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/api/v1/assets/upload"):
            calls["upload"] += 1
            assert request.headers["X-App-Name"] == "imageKit"
            return httpx.Response(200, json={"success": True, "data": {"rel": "imageKit/ab/cd/x_binary", "id": "wxid1"}})
        if "/api/v1/assets/sign" in url:
            calls["sign"] += 1
            return httpx.Response(200, json={"success": True, "data": {"imageKit/ab/cd/x_binary": {"url": "http://wx.test/serve/x?sig=abc"}}})
        if request.method == "DELETE":
            calls["delete"] += 1
            return httpx.Response(200, json={"success": True, "data": {"deleted": True}})
        calls["serve"] += 1
        return httpx.Response(200, content=b"WX-BYTES")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bs, "get_asset_gateway", lambda app: wx.AssetGateway(app, transport=transport))
    monkeypatch.setattr(bs, "get_wanxiang_client", lambda: wx.WanxiangClient(base_url="http://wx.test", transport=transport))

    store = WanxiangByteStore("imageKit")
    stored = await store.put("a1/image.png", b"PNG", mime="image/png")
    assert stored == {"rel": "imageKit/ab/cd/x_binary", "id": "wxid1"}
    assert await store.get("imageKit/ab/cd/x_binary") == b"WX-BYTES"
    assert await store.sign_url("imageKit/ab/cd/x_binary") == "http://wx.test/serve/x?sig=abc"
    await store.delete("imageKit/ab/cd/x_binary", native_id="wxid1")
    assert calls == {"upload": 1, "sign": 2, "serve": 1, "delete": 1}


@pytest.mark.asyncio
async def test_wanxiang_store_end_to_end_save_with_remote_bytes(wx_env, monkeypatch, tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/api/v1/assets/upload"):
            return httpx.Response(200, json={"success": True, "data": {"rel": "imageKit/ff/ee/y_binary", "id": "wxid2"}})
        if "/api/v1/assets/sign" in url:
            return httpx.Response(200, json={"success": True, "data": {"imageKit/ff/ee/y_binary": {"url": "http://wx.test/s?sig=z"}}})
        return httpx.Response(200, content=b"REMOTE")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bs, "get_asset_gateway", lambda app: wx.AssetGateway(app, transport=transport))
    monkeypatch.setattr(bs, "get_wanxiang_client", lambda: wx.WanxiangClient(base_url="http://wx.test", transport=transport))

    store = AssetStore(
        kind="image",
        meta_root=tmp_path / "wxassets",
        byte_store=WanxiangByteStore("imageKit"),
        primary=ArtifactSpec("primary", "image.png", "image/png"),
    )
    meta = await store.save(record={"prompt": "x"}, artifacts={"primary": b"PNGDATA"}, visibility="public")
    art = meta["artifacts"]["primary"]
    assert art["rel"] == "imageKit/ff/ee/y_binary" and art["id"] == "wxid2"
    assert await store.read(str(meta["id"]), "primary") == b"REMOTE"

