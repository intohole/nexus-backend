"""nexus.automation.scaffold 守底：排程计算、Mixin 列、Router 工厂装配（不依赖数据库）。"""
from datetime import datetime

from sqlalchemy.orm import DeclarativeBase

from nexus.automation import AutomationEngine
from nexus.automation.scaffold import (
    AutomationRuleMixin,
    AutomationRunMixin,
    build_automation_router,
    compute_next_run,
    rule_to_dict,
)


class _Base(DeclarativeBase):
    pass


class _Rule(AutomationRuleMixin, _Base):
    __tablename__ = "scaffold_test_rule"


class _Run(AutomationRunMixin, _Base):
    __tablename__ = "scaffold_test_run"


def test_compute_next_run_variants():
    now = datetime(2026, 12, 21, 10, 0, 0)
    assert compute_next_run("event", {}, now) is None
    daily = compute_next_run("schedule", {"every": "days", "value": 1, "at": "18:00"}, now)
    assert daily is not None and daily.hour == 18 and daily.date() == now.date()
    cron = compute_next_run(
        "schedule", {"cron": {"hour": 9, "minute": 30, "day_of_week": "mon-fri"}}, now)
    assert cron is not None and cron.hour == 9 and cron.weekday() < 5 and cron > now


def test_mixins_declare_columns_without_own_table():
    rule_cols = set(_Rule.__table__.columns.keys())
    assert {"id", "user_id", "trigger_type", "trigger_config", "action_type",
            "next_run_at", "run_count", "enabled"} <= rule_cols
    run_cols = set(_Run.__table__.columns.keys())
    assert {"id", "rule_id", "user_id", "status", "items", "summary"} <= run_cols
    assert _Rule.__tablename__ == "scaffold_test_rule"
    assert _Run.__tablename__ == "scaffold_test_run"


def test_rule_serialization_shape():
    rule = _Rule(user_id=1, name="x", action_type="a")
    data = rule_to_dict(rule)
    assert data["name"] == "x" and data["action_type"] == "a"
    assert "next_run_at" in data and "run_count" in data


def test_router_factory_builds_standard_endpoints():
    async def _user() -> int:
        return 1

    async def _session():
        yield None

    def _engine() -> AutomationEngine:
        return AutomationEngine()

    def _ctx(_session) -> object:
        return lambda rule, now, run: None

    def _ok(*args, **kwargs):
        return args

    def _err(*args, **kwargs):
        return args

    router = build_automation_router(
        rule_model=_Rule, run_model=_Run, engine_builder=_engine, ctx_builder=_ctx,
        user_dep=_user, session_dep=_session, ok=_ok, err=_err,
        templates=[], trigger_presets=[], prefix="/automation")
    paths = {route.path for route in router.routes}
    assert "/automation/options" in paths
    assert "/automation" in paths
    assert "/automation/{rule_id}/run" in paths
    assert "/automation/{rule_id}/runs/{run_id}" in paths
