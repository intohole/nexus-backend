"""通用自动化任务 Router 工厂：标准端点组，依赖（模型/引擎/认证/会话/响应）全部注入。"""
from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from nexus.automation import AutomationEngine
from nexus.automation.scaffold import service
from nexus.automation.scaffold.models import DEFAULT_RULE_NAME, NAME_MAX_LEN
from nexus.automation.scaffold.schedule import rule_to_dict, run_to_dict


class RuleCreate(BaseModel):
    name: str = Field(default=DEFAULT_RULE_NAME, max_length=NAME_MAX_LEN)
    trigger_type: str = Field(default="schedule")
    trigger_config: dict = Field(default_factory=dict)
    action_type: str = Field(default="")
    action_config: dict = Field(default_factory=dict)
    enabled: bool = Field(default=True)


class RuleUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=NAME_MAX_LEN)
    trigger_type: str | None = Field(default=None)
    trigger_config: dict | None = Field(default=None)
    action_config: dict | None = Field(default=None)
    enabled: bool | None = Field(default=None)


def build_automation_router(
    *,
    rule_model: type,
    run_model: type,
    engine_builder: Callable[[], AutomationEngine],
    ctx_builder: Callable[[AsyncSession], Callable],
    user_dep: Callable,
    session_dep: Callable,
    ok: Callable[..., object],
    err: Callable[..., object],
    templates: list[dict],
    trigger_presets: list[dict],
    prefix: str = "/automation",
    tags: list[str] | None = None,
    serialize_rule: Callable[[object], dict] = rule_to_dict,
    serialize_run: Callable[[object], dict] = run_to_dict,
    augment_rule: Callable | None = None,
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=tags or ["自动化任务"])
    engine = engine_builder()

    @router.get("/options")
    async def options(user_id: int = Depends(user_dep)) -> object:
        return ok({"templates": templates, "trigger_presets": trigger_presets}, "获取成功")

    @router.get("")
    async def list_items(user_id: int = Depends(user_dep),
                         session: AsyncSession = Depends(session_dep)) -> object:
        try:
            rules = await service.list_rules(session, rule_model, user_id)
            data = []
            for rule in rules:
                item = serialize_rule(rule)
                if augment_rule is not None:
                    item = await augment_rule(session, user_id, rule, item)
                data.append(item)
            return ok(data, "获取成功")
        except Exception:
            return err("获取任务列表失败", 500)

    @router.post("")
    async def create(body: RuleCreate, user_id: int = Depends(user_dep),
                     session: AsyncSession = Depends(session_dep)) -> object:
        try:
            rule = await service.create_rule(session, rule_model, user_id, body.model_dump())
            await session.commit()
            return ok(serialize_rule(rule), "任务已创建")
        except Exception:
            return err("创建任务失败", 500)

    @router.put("/{rule_id}")
    async def update(rule_id: int, body: RuleUpdate, user_id: int = Depends(user_dep),
                     session: AsyncSession = Depends(session_dep)) -> object:
        try:
            rule = await service.update_rule(
                session, rule_model, user_id, rule_id, body.model_dump(exclude_unset=True))
            if rule is None:
                return err("任务不存在", 404)
            await session.commit()
            return ok(serialize_rule(rule), "已更新")
        except Exception:
            return err("更新任务失败", 500)

    @router.delete("/{rule_id}")
    async def remove(rule_id: int, user_id: int = Depends(user_dep),
                     session: AsyncSession = Depends(session_dep)) -> object:
        try:
            deleted = await service.delete_rule(session, rule_model, user_id, rule_id)
            if not deleted:
                return err("任务不存在", 404)
            await session.commit()
            return ok({"deleted": rule_id}, "已删除")
        except Exception:
            return err("删除任务失败", 500)

    @router.post("/{rule_id}/run")
    async def run(rule_id: int, user_id: int = Depends(user_dep),
                  session: AsyncSession = Depends(session_dep)) -> object:
        try:
            run_obj = await service.run_now(
                session, rule_model, run_model, engine, ctx_builder, user_id, rule_id)
            if run_obj is None:
                return err("任务不存在", 404)
            await session.commit()
            return ok(serialize_run(run_obj), "已运行")
        except Exception:
            return err("运行任务失败", 500)

    @router.get("/{rule_id}/runs")
    async def runs(rule_id: int, user_id: int = Depends(user_dep),
                   session: AsyncSession = Depends(session_dep)) -> object:
        try:
            items = await service.list_runs(session, run_model, user_id, rule_id)
            return ok([serialize_run(r) for r in items], "获取成功")
        except Exception:
            return err("获取运行历史失败", 500)

    @router.get("/{rule_id}/runs/{run_id}")
    async def run_detail(rule_id: int, run_id: int, user_id: int = Depends(user_dep),
                         session: AsyncSession = Depends(session_dep)) -> object:
        try:
            run_obj = await service.get_run(session, run_model, user_id, rule_id, run_id)
            if run_obj is None:
                return err("运行记录不存在", 404)
            return ok(serialize_run(run_obj), "获取成功")
        except Exception:
            return err("获取运行详情失败", 500)

    return router


__all__ = ["build_automation_router", "RuleCreate", "RuleUpdate"]
