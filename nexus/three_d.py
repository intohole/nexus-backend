"""一句话→3D 通用原语：意图分类 + 程序化 three.js 通道 + Tripo 资产通道.

程序化通道：几何/结构/教学演示类 → LLM 生成自包含 three.js HTML →
three_d_guard 预检 → 返回 HTML（消费方 iframe sandbox+CSP 渲染，本模块
不落库）。零第三方积分消耗，LLM token 分钱级/次，端到端 5-15 秒。
服务通道：有机形体/角色/资产类 → ImageService 文生图预览（确认门，
feature=image 计费）→ 用户确认 → Tripo image-to-model → 轮询终态 →
GLB/预览图落盘消费方存储 → 我方静态 URL（Tripo 签名链接短时且资产
7 天过期，禁直连外链）。积分硬闸：precheck 结果非 allowed 一律拒单，
credits 故障放行态（credits_unavailable/credits_disabled）同样拒单
（真金白银通道 fail-closed，与 image.py 生图 fail-open 相反）；扣费
charge-on-success（GLB 落盘后 consume），任务失败零扣费，Tripo 侧
失败自动退其积分。任务态在 DB，查询时惰性结算，无后台轮询 job。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx
from sqlalchemy import DateTime, Float, Integer, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from nexus.database import Base
from nexus.logging import get_logger
from nexus.three_d_guard import ThreeDGuardError, check_html
from nexus.utils.time import TimeUtils

logger = get_logger("nexus.three_d")

TRIPO_BASE_URL = os.environ.get("THREE_D_TRIPO_BASE_URL", "https://openapi.tripo3d.com/v3")
TRIPO_MODEL_VERSION = "v3.1-20260211"
ASSET_CREDITS = 30.0
ASSET_TASK_TIMEOUT_MIN = 30
PROGRAMMATIC_MAX_ATTEMPTS: int = int(os.getenv("THREE_D_PROGRAMMATIC_MAX_ATTEMPTS", "") or 3)

CLASSIFY_SYSTEM = (
    "你是 3D 生成路由器。判断用户需求走哪条通道："
    "programmatic=几何体/结构示意/教学演示/数据可视化/机械原理/低多边形场景，"
    "适合用 three.js 代码参数化构建；"
    "asset=有机形体/角色/生物/写实物品/手办感资产，需要真网格模型；"
    "reject=与 3D 无关的需求。只输出 JSON。"
)

WRITER_SYSTEM = (
    "你是 three.js 场景工程师。输出一个完整自包含的 HTML 文件（从 <!DOCTYPE html> 开始），"
    "满足以下全部约束：\n"
    "1. 唯一允许的外链是 <script type=\"module\"> 中 import three："
    "https://cdn.jsdmirror.com/npm/three@0.170.0/build/three.module.js"
    "（OrbitControls 等 examples 模块用 https://cdn.jsdmirror.com/npm/three@0.170.0/examples/jsm/... 同前缀）。\n"
    "2. 禁止 fetch/XMLHttpRequest/WebSocket/eval/Worker/localStorage/sessionStorage/iframe/"
    "window.parent/window.top/location 修改等一切网络外呼与跨 frame 访问；"
    "场景图分组对象不要命名为 parent/top/self。\n"
    "3. 单位统一米制，物体比例符合常识，物体放置在原点附近地面上方，相机默认能看到完整主体。\n"
    "4. 内置 three.js 内置几何与材质即可，不加载任何外部模型/贴图文件。\n"
    "5. 交互：OrbitControls 可旋转缩放（import 自 examples/jsm/controls/OrbitControls.js），"
    "可加缓慢自转；灯光用环境光+方向光。\n"
    "6. 首帧渲染成功后必须执行：document.body.setAttribute('data-3d-done','1')。\n"
    "7. body 背景浅色，画面干净，无文字说明面板。只输出 HTML，不要任何解释文字。"
)


class ThreeDTaskRow(Base):
    __tablename__ = "three_d_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prompt: Mapped[str] = mapped_column(String(1000), default="")
    route: Mapped[str] = mapped_column(String(20), default="asset")
    status: Mapped[str] = mapped_column(String(20), default="preview_ready")
    provider_task_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    image_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    glb_path: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    preview_path: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    credits_cost: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: TimeUtils.now_utc())
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: TimeUtils.now_utc())

    __table_args__ = ({"sqlite_autoincrement": True},)


def _resolve_tripo_key() -> str:
    return os.environ.get("THREE_D_TRIPO_API_KEY", "")


class ThreeDAssetError(RuntimeError):
    pass


class ThreeDService:
    async def classify(self, prompt: str) -> dict[str, object]:
        from nexus.llm import get_llm_service

        raw = await get_llm_service().ask_json(
            f"用户需求：{prompt}\n输出 {{\"route\": \"programmatic|asset|reject\", \"reason\": \"一句话理由\"}}",
            system=CLASSIFY_SYSTEM,
            task_type="three_d_classify",
            max_tokens=200,
        )
        assert isinstance(raw, dict)
        route = str(raw.get("route") or "reject")
        if route not in ("programmatic", "asset", "reject"):
            route = "reject"
        return {"route": route, "reason": str(raw.get("reason") or "")}

    async def generate_programmatic(self, prompt: str, max_chars: int = 12000) -> str:
        from nexus.llm import get_llm_service

        feedback = ""
        for attempt in range(PROGRAMMATIC_MAX_ATTEMPTS):
            ask = f"需求：{prompt}\n{feedback}\n请输出完整 HTML。" if feedback else f"需求：{prompt}\n请输出完整 HTML。"
            html = await get_llm_service().ask(
                ask, system=WRITER_SYSTEM, task_type="three_d_write",
                max_tokens=8000, temperature=0.4, timeout=120.0,
            )
            html = _strip_code_fence(str(html or ""))
            try:
                check_html(html, max_chars=max_chars)
                return html
            except ThreeDGuardError as exc:
                feedback = f"上一版未通过静态预检：{exc}。修正后重新输出完整 HTML。"
                logger.warning("three_d programmatic attempt %s guard reject: %s", attempt + 1, exc)
        raise ThreeDAssetError(
            f"程序化生成连续 {PROGRAMMATIC_MAX_ATTEMPTS} 次未通过预检，请改述需求或走资产通道"
        )

    async def create_asset_preview(
        self, db: AsyncSession, user_id: int | str, prompt: str
    ) -> ThreeDTaskRow:
        from nexus.image import get_image_service

        image_url = await get_image_service().generate(
            prompt=f"单个 3D 物体，居中，纯白背景，柔和光照，适合生成 3D 模型：{prompt}",
            size="1024x1024", n=1,
        )
        if not image_url:
            raise ThreeDAssetError("预览图生成失败，请稍后重试")
        task = ThreeDTaskRow(
            prompt=prompt[:1000], route="asset", status="preview_ready", image_url=image_url[:1000]
        )
        db.add(task)
        await db.commit()
        logger.info("three_d preview ready id=%s user=%s", task.id, user_id)
        return task

    async def confirm_asset(
        self, db: AsyncSession, task_id: int, user_id: int | str
    ) -> ThreeDTaskRow:
        from nexus.credits import CreditsInsufficientError, get_credits_service

        task = await self._get_task(db, task_id)
        if task.status != "preview_ready":
            raise ThreeDAssetError(f"任务状态 {task.status} 不可确认")
        pre = await get_credits_service().precheck("3d", user_id=user_id, cost_factor=ASSET_CREDITS)
        if not pre.allowed or pre.reason != "ok":
            raise CreditsInsufficientError(
                f"3D 资产生成需 {ASSET_CREDITS:.0f} 积分，预检未通过（{pre.reason}）"
            )
        api_key = _resolve_tripo_key()
        if not api_key:
            raise ThreeDAssetError("Tripo API key 未配置（THREE_D_TRIPO_API_KEY），资产通道暂不可用")
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{TRIPO_BASE_URL}/generation/image-to-model",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"input": task.image_url, "model": TRIPO_MODEL_VERSION},
            )
        if resp.status_code != 200:
            raise ThreeDAssetError(f"Tripo 提交失败：{resp.status_code} {resp.text[:200]}")
        data = resp.json().get("data") or {}
        provider_task_id = str(data.get("task_id") or "")
        if not provider_task_id:
            raise ThreeDAssetError(f"Tripo 未返回 task_id：{str(data)[:200]}")
        task.provider_task_id = provider_task_id
        task.status = "submitted"
        task.credits_cost = ASSET_CREDITS
        task.updated_at = TimeUtils.now_utc()
        await db.commit()
        return task

    async def settle_asset(
        self, db: AsyncSession, task_id: int, storage_dir: Path
    ) -> ThreeDTaskRow:
        from nexus.credits import get_credits_service

        task = await self._get_task(db, task_id)
        if task.status in ("success", "failed"):
            return task
        if task.status != "submitted" or not task.provider_task_id:
            return task
        created = task.updated_at or task.created_at
        if TimeUtils.now_utc() - _as_utc(created) > timedelta(minutes=ASSET_TASK_TIMEOUT_MIN):
            task.status = "failed"
            task.error = "任务超时未完成，积分未扣，可直接重新发起"
            await db.commit()
            return task
        api_key = _resolve_tripo_key()
        if not api_key:
            return task
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{TRIPO_BASE_URL}/tasks/{task.provider_task_id}",
                headers={"Authorization": f"Bearer {api_key}"},
            )
        if resp.status_code != 200:
            logger.warning("three_d poll %s http %s", task_id, resp.status_code)
            return task
        data: dict[str, object] = resp.json().get("data") or {}
        status = str(data.get("status") or "")
        if status in ("queued", "running"):
            return task
        if status != "success":
            task.status = "failed"
            task.error = f"Tripo 任务终态 {status}，积分未扣，Tripo 侧积分自动退回"
            task.updated_at = TimeUtils.now_utc()
            await db.commit()
            return task
        output: dict[str, object] = data.get("output") or {}
        model_url = str(output.get("model_url") or "")
        preview_url = str(output.get("rendered_image_url") or "")
        if not model_url:
            task.status = "failed"
            task.error = "Tripo 成功但未返回 model_url"
            await db.commit()
            return task
        storage_dir.mkdir(parents=True, exist_ok=True)
        glb_path = storage_dir / f"{task.id}.glb"
        async with httpx.AsyncClient(timeout=180.0) as client:
            file_resp = await client.get(model_url)
            file_resp.raise_for_status()
            glb_path.write_bytes(file_resp.content)
            if preview_url:
                prev_resp = await client.get(preview_url)
                if prev_resp.status_code == 200:
                    (storage_dir / f"{task.id}_preview.jpg").write_bytes(prev_resp.content)
                    task.preview_path = f"{task.id}_preview.jpg"
        task.glb_path = glb_path.name
        task.status = "success"
        task.updated_at = TimeUtils.now_utc()
        await db.commit()
        try:
            await get_credits_service().consume(
                "3d", cost_factor=ASSET_CREDITS,
                ref_id=f"three_d:{task.id}", description="3D 资产生成",
            )
            task.credits_cost = ASSET_CREDITS
            await db.commit()
        except Exception as exc:
            logger.error("three_d consume %s 失败待补账: %s", task.id, exc)
            task.credits_cost = -ASSET_CREDITS
            await db.commit()
        return task

    async def _get_task(self, db: AsyncSession, task_id: int) -> ThreeDTaskRow:
        row = (await db.execute(select(ThreeDTaskRow).where(ThreeDTaskRow.id == task_id))).scalar_one_or_none()
        if row is None:
            raise ThreeDAssetError(f"任务不存在：{task_id}")
        return row


def _strip_code_fence(text: str) -> str:
    t = text.strip()
    start = -1
    for marker in ("<!DOCTYPE", "<!doctype", "<html", "<HTML"):
        idx = t.find(marker)
        if idx != -1 and (start == -1 or idx < start):
            start = idx
    if start > 0:
        t = t[start:]
    if t.startswith("```"):
        lines = t.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    end = t.rfind("```")
    if end != -1:
        t = t[:end].rstrip()
    return t


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def get_three_d_service() -> ThreeDService:
    return ThreeDService()
