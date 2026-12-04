"""three_d_api 端点工厂守底：页面/鉴权墙/分类分发/产物穿越防护.

LLM 通道 stub 三分类服务，鉴权走默认登录墙（无凭证 401）与
dependency_overrides 放行双形态；storage_dir 落 tmp_path 隔离。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import nexus.three_d_api as td_api
from nexus import create_three_d_router
from nexus.three_d import ThreeDService, ThreeDTaskRow


class _StubService(ThreeDService):
    def __init__(self) -> None:
        self.programmatic_html = "<!DOCTYPE html><html><body>ok</body></html>"

    async def classify(self, prompt: str) -> dict[str, object]:
        if "手办" in prompt or "恐龙" in prompt:
            return {"route": "asset", "reason": "有机形体"}
        if "诗" in prompt:
            return {"route": "reject", "reason": "与 3D 无关"}
        return {"route": "programmatic", "reason": "几何教学演示"}

    async def generate_programmatic(self, prompt: str, max_chars: int = 12000) -> str:
        return self.programmatic_html

    async def create_asset_preview(self, db, user_id, prompt: str) -> ThreeDTaskRow:
        task = ThreeDTaskRow(prompt=prompt[:1000], route="asset", status="preview_ready", image_url="https://x/img.jpg")
        db.add(task)
        await db.commit()
        return task


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    stub = _StubService()
    monkeypatch.setattr(td_api, "get_three_d_service", lambda: stub)
    app = FastAPI()
    app.include_router(create_three_d_router(storage_dir=tmp_path / "three_d"))
    return TestClient(app, raise_server_exceptions=False)


def test_viewer_page_served(client: TestClient) -> None:
    resp = client.get("/3d")
    assert resp.status_code == 200
    assert "三维工坊" in resp.text


def test_generate_requires_auth(client: TestClient) -> None:
    resp = client.post("/api/3d/generate", json={"prompt": "正方体演示"})
    assert resp.status_code == 401


def test_generate_programmatic_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def _uid() -> str:
        return "42"

    app = client.app
    from nexus import get_current_user_id_required

    app.dependency_overrides[get_current_user_id_required] = _uid
    resp = client.post("/api/3d/generate", json={"prompt": "正方体几何演示"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["route"] == "programmatic"
    assert body["html"].startswith("<!DOCTYPE html>")


def test_generate_reject_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _uid() -> str:
        return "42"

    from nexus import get_current_user_id_required

    client.app.dependency_overrides[get_current_user_id_required] = _uid
    resp = client.post("/api/3d/generate", json={"prompt": "帮我写一首诗"})
    assert resp.status_code == 422


def test_asset_file_blocks_traversal(tmp_path: Path) -> None:
    app = FastAPI()
    app.include_router(create_three_d_router(storage_dir=tmp_path))

    async def _uid() -> str:
        return "42"

    from nexus import get_current_user_id_required

    app.dependency_overrides[get_current_user_id_required] = _uid
    tc = TestClient(app, raise_server_exceptions=False)
    assert tc.get("/api/3d/assets/..%2Fsecret.glb").status_code == 404
    assert tc.get("/api/3d/assets/notes.txt").status_code == 404
