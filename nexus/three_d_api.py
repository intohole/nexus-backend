"""一句话→3D 端点工厂：消费应用一行 include 即得端点+页面+产物服务.

消费形态（auth_router 同款工厂协议）：
    from nexus import create_three_d_router
    app.include_router(create_three_d_router(storage_dir=data_dir / "three_d"))

供给面：POST {prefix}/generate（分类+双通道分发，force_route 一键改道）、
POST {prefix}/confirm（资产通道预览确认门）、GET {prefix}/task/{id}（查询
即惰性结算）、GET {prefix}/tasks（最近列表）、GET {prefix}/app（内置查看器
页面，three_d_static 包内资源）、GET {prefix}/assets/{name}（GLB/预览图
产物服务，basename 白名单防穿越）。鉴权统一 nexus 登录墙
（get_current_user_id_required），资产通道计费走 credits feature=3d。
任务表 three_d_tasks 挂 nexus Base，消费方 create_all 自动建表。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus import get_current_user_id_required, get_db
from nexus.three_d import (
    ASSET_CREDITS,
    ThreeDAssetError,
    ThreeDTaskRow,
    get_three_d_service,
)

_PACKAGE_STATIC = Path(__file__).resolve().parent / "three_d_static"
_ASSET_SUFFIXES = (".glb", ".jpg", ".png")


async def _db_session() -> AsyncGenerator[AsyncSession, None]:
    async for session in get_db():
        yield session


class _GenerateRequest(BaseModel):
    prompt: str = Field(min_length=2, max_length=500)
    force_route: Optional[str] = Field(default=None, description="programmatic|asset，绕过分类一键改道")


class _ConfirmRequest(BaseModel):
    task_id: int


def _payload(task: ThreeDTaskRow) -> dict[str, object]:
    data: dict[str, object] = {
        "task_id": task.id,
        "status": task.status,
        "route": task.route,
        "prompt": task.prompt,
    }
    if task.status == "preview_ready":
        data["preview_url"] = task.image_url
        data["credits_cost"] = ASSET_CREDITS
    if task.status == "success":
        data["glb_file"] = task.glb_path
        if task.preview_path:
            data["preview_file"] = task.preview_path
    if task.status == "failed":
        data["error"] = task.error
    return data


def create_three_d_router(
    storage_dir: Path,
    prefix: str = "/api/3d",
    page_path: str = "/3d",
) -> APIRouter:
    storage_dir = Path(storage_dir)
    storage_dir.mkdir(parents=True, exist_ok=True)
    router = APIRouter(tags=["three-d"])

    @router.post(f"{prefix}/generate")
    async def generate(
        req: _GenerateRequest,
        uid: str = Depends(get_current_user_id_required),
        db: AsyncSession = Depends(_db_session),
    ) -> dict[str, object]:
        svc = get_three_d_service()
        route = req.force_route
        reason = "用户指定通道"
        if route not in ("programmatic", "asset"):
            verdict = await svc.classify(req.prompt)
            route = str(verdict.get("route") or "reject")
            reason = str(verdict.get("reason") or "")
        if route == "reject":
            raise HTTPException(status_code=422, detail=f"不是 3D 需求：{reason}")
        if route == "programmatic":
            html = await svc.generate_programmatic(req.prompt)
            return {"route": "programmatic", "html": html, "reason": reason}
        task = await svc.create_asset_preview(db, uid, req.prompt)
        return {"route": "asset", "task_id": task.id, "preview_url": task.image_url, "reason": reason}

    @router.post(f"{prefix}/confirm")
    async def confirm(
        req: _ConfirmRequest,
        uid: str = Depends(get_current_user_id_required),
        db: AsyncSession = Depends(_db_session),
    ) -> dict[str, object]:
        try:
            task = await get_three_d_service().confirm_asset(db, req.task_id, uid)
        except ThreeDAssetError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return {"task_id": task.id, "status": task.status, "credits_cost": ASSET_CREDITS}

    @router.get(f"{prefix}/task/{{task_id}}")
    async def task_status(
        task_id: int,
        uid: str = Depends(get_current_user_id_required),
        db: AsyncSession = Depends(_db_session),
    ) -> dict[str, object]:
        try:
            task = await get_three_d_service().settle_asset(db, task_id, storage_dir)
        except ThreeDAssetError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return _payload(task)

    @router.get(f"{prefix}/tasks")
    async def list_recent_tasks(
        limit: int = 20,
        uid: str = Depends(get_current_user_id_required),
        db: AsyncSession = Depends(_db_session),
    ) -> dict[str, object]:
        rows = (
            (await db.execute(select(ThreeDTaskRow).order_by(ThreeDTaskRow.id.desc()).limit(limit)))
            .scalars()
            .all()
        )
        return {"tasks": [_payload(t) for t in rows]}

    @router.get(f"{prefix}/assets/{{name}}")
    async def asset_file(
        name: str,
        uid: str = Depends(get_current_user_id_required),
    ) -> FileResponse:
        safe = Path(name).name
        if not safe.endswith(_ASSET_SUFFIXES) or safe != name:
            raise HTTPException(status_code=404, detail="产物不存在")
        path = storage_dir / safe
        if not path.is_file():
            raise HTTPException(status_code=404, detail="产物不存在")
        media = "model/gltf-binary" if safe.endswith(".glb") else "image/jpeg"
        return FileResponse(path, media_type=media)

    @router.get(page_path)
    async def viewer_page() -> FileResponse:
        return FileResponse(_PACKAGE_STATIC / "index.html", media_type="text/html")

    return router
