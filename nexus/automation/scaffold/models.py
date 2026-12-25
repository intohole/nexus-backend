"""规则表与运行表的声明式 Mixin（业务子类化后建自己的表；Mixin 本身不建表）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from nexus.utils.time import TimeUtils

NAME_MAX_LEN = 80
MESSAGE_MAX_LEN = 300
DEFAULT_RULE_NAME = "自动化任务"


class AutomationRuleMixin:
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(NAME_MAX_LEN), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(20), nullable=False, default="schedule")
    trigger_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    action_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    condition_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    condition_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(default=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_message: Mapped[str | None] = mapped_column(String(MESSAGE_MAX_LEN), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=TimeUtils.now_naive, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=TimeUtils.now_naive, onupdate=TimeUtils.now_naive, nullable=False)


class AutomationRunMixin:
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    items: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    summary: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=TimeUtils.now_naive, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


__all__ = ["AutomationRuleMixin", "AutomationRunMixin"]
