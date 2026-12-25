"""通用规则/运行 CRUD（model 与 session 由调用方注入，不绑定具体业务）。"""
from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus.automation import AutomationEngine
from nexus.automation.scaffold.models import DEFAULT_RULE_NAME, NAME_MAX_LEN
from nexus.automation.scaffold.schedule import compute_next_run, execute_rule, run_to_dict

RUNS_DEFAULT_LIMIT = 20
CtxBuilder = Callable[[AsyncSession], Callable]


async def create_rule(session: AsyncSession, rule_model: type, user_id: int, payload: dict):
    next_run = compute_next_run(payload.get("trigger_type"), payload.get("trigger_config"))
    rule = rule_model(
        user_id=user_id,
        name=str(payload.get("name") or DEFAULT_RULE_NAME)[:NAME_MAX_LEN],
        trigger_type=str(payload.get("trigger_type") or "schedule"),
        trigger_config=payload.get("trigger_config") or {},
        action_type=str(payload.get("action_type") or ""),
        action_config=payload.get("action_config") or {},
        enabled=bool(payload.get("enabled", True)),
        next_run_at=next_run,
    )
    session.add(rule)
    await session.flush()
    return rule


async def list_rules(session: AsyncSession, rule_model: type, user_id: int) -> list:
    return list((await session.execute(
        select(rule_model).where(rule_model.user_id == user_id)
        .order_by(rule_model.created_at.desc())
    )).scalars().all())


async def get_rule(session: AsyncSession, rule_model: type, user_id: int, rule_id: int):
    return (await session.execute(
        select(rule_model).where(rule_model.id == rule_id, rule_model.user_id == user_id)
    )).scalar_one_or_none()


async def update_rule(session: AsyncSession, rule_model: type, user_id: int,
                      rule_id: int, payload: dict):
    rule = await get_rule(session, rule_model, user_id, rule_id)
    if rule is None:
        return None
    if payload.get("name"):
        rule.name = str(payload["name"])[:NAME_MAX_LEN]
    if "trigger_type" in payload or "trigger_config" in payload:
        rule.trigger_type = str(payload.get("trigger_type") or rule.trigger_type)
        rule.trigger_config = payload.get("trigger_config", rule.trigger_config) or {}
        rule.next_run_at = compute_next_run(rule.trigger_type, rule.trigger_config)
    if "action_config" in payload:
        rule.action_config = payload.get("action_config") or {}
    if "enabled" in payload:
        rule.enabled = bool(payload["enabled"])
        if rule.enabled and rule.next_run_at is None:
            rule.next_run_at = compute_next_run(rule.trigger_type, rule.trigger_config)
    await session.flush()
    return rule


async def delete_rule(session: AsyncSession, rule_model: type, user_id: int, rule_id: int) -> bool:
    rule = await get_rule(session, rule_model, user_id, rule_id)
    if rule is None:
        return False
    await session.delete(rule)
    await session.flush()
    return True


async def run_now(session: AsyncSession, rule_model: type, run_model: type,
                  engine: AutomationEngine, ctx_builder: CtxBuilder, user_id: int, rule_id: int):
    rule = await get_rule(session, rule_model, user_id, rule_id)
    if rule is None:
        return None
    _, run = await execute_rule(session, rule, run_model, engine, ctx_builder(session))
    return run


async def list_runs(session: AsyncSession, run_model: type, user_id: int, rule_id: int,
                    limit: int = RUNS_DEFAULT_LIMIT) -> list:
    return list((await session.execute(
        select(run_model).where(run_model.rule_id == rule_id, run_model.user_id == user_id)
        .order_by(run_model.id.desc()).limit(limit)
    )).scalars().all())


async def get_run(session: AsyncSession, run_model: type, user_id: int, rule_id: int, run_id: int):
    return (await session.execute(
        select(run_model).where(
            run_model.id == run_id, run_model.rule_id == rule_id, run_model.user_id == user_id)
    )).scalar_one_or_none()


async def latest_run(session: AsyncSession, run_model: type, user_id: int,
                     rule_id: int) -> dict | None:
    runs = await list_runs(session, run_model, user_id, rule_id, limit=1)
    return run_to_dict(runs[0]) if runs else None


__all__ = [
    "create_rule", "list_rules", "get_rule", "update_rule", "delete_rule",
    "run_now", "list_runs", "get_run", "latest_run", "RUNS_DEFAULT_LIMIT",
]
