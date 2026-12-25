"""排程计算与到期执行（复用 nexus.automation 引擎，session/model 由调用方注入）。"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus.automation import AutomationContext, AutomationEngine, EventTrigger, ScheduleTrigger
from nexus.automation.base import RuleProtocol
from nexus.automation.scaffold.models import MESSAGE_MAX_LEN
from nexus.utils.time import TimeUtils

_RULE_FIELDS: tuple[str, ...] = (
    "id", "user_id", "name", "trigger_type", "trigger_config", "action_type",
    "action_config", "enabled", "next_run_at", "last_run_at", "last_status",
    "last_message", "run_count",
)
_RUN_FIELDS: tuple[str, ...] = (
    "id", "rule_id", "user_id", "task_id", "status", "items", "summary",
    "started_at", "finished_at",
)

CtxFactory = Callable[[RuleProtocol, datetime, object], AutomationContext]


def compute_next_run(trigger_type: str | None, trigger_config: dict | None,
                     now: datetime | None = None) -> datetime | None:
    now = now or TimeUtils.now_naive()
    config = trigger_config or {}
    if trigger_type == "event":
        return EventTrigger().next_run_at(now, config)
    if trigger_type in (None, "", "schedule"):
        return ScheduleTrigger().next_run_at(now, config)
    return None


def _iso(value: object) -> object:
    return value.isoformat() if isinstance(value, datetime) else value


def rule_to_dict(rule: object) -> dict[str, object]:
    return {field: _iso(getattr(rule, field, None)) for field in _RULE_FIELDS}


def run_to_dict(run: object) -> dict[str, object]:
    return {field: _iso(getattr(run, field, None)) for field in _RUN_FIELDS}


async def execute_rule(session: AsyncSession, rule: object, run_model: type,
                       engine: AutomationEngine, ctx_factory: CtxFactory,
                       now: datetime | None = None):
    now = now or TimeUtils.now_naive()
    run = run_model(
        rule_id=getattr(rule, "id", None), user_id=getattr(rule, "user_id", None),
        task_id=f"auto-{uuid.uuid4().hex[:16]}", status="running", started_at=now,
    )
    session.add(run)
    await session.flush()

    def _factory(rule_row: RuleProtocol, at: datetime) -> AutomationContext:
        return ctx_factory(rule_row, at, run)

    outcome = await engine.run_rule(rule, _factory, now)
    run.status = "ok" if outcome.ok else "failed"
    run.finished_at = TimeUtils.now_naive()
    if not getattr(run, "summary", None):
        run.summary = outcome.message
    rule.last_run_at = now
    rule.last_status = outcome.status
    rule.last_message = (outcome.message or "")[:MESSAGE_MAX_LEN]
    rule.next_run_at = outcome.next_run_at
    rule.run_count = int(rule.run_count or 0) + 1
    await session.flush()
    return outcome, run


async def scan_due_rules(session: AsyncSession, rule_model: type, run_model: type,
                         engine: AutomationEngine, ctx_factory: CtxFactory,
                         now: datetime | None = None, limit: int = 100):
    now = now or TimeUtils.now_naive()
    rules = list((await session.execute(
        select(rule_model).where(rule_model.enabled.is_(True))
    )).scalars().all())
    due = [
        rule for rule in rules
        if str(getattr(rule, "trigger_type", "") or "") != "event"
        and (rule.next_run_at is None or rule.next_run_at <= now)
    ]
    results = []
    for rule in due[:limit]:
        results.append(await execute_rule(session, rule, run_model, engine, ctx_factory, now))
    return results


__all__ = [
    "CtxFactory", "compute_next_run", "execute_rule", "scan_due_rules",
    "rule_to_dict", "run_to_dict",
]
