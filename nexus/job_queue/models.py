"""任务队列模型：跨进程可恢复的作业行（排队 / 租约认领 / 心跳 / 退避重试 / 终态）。

表挂 nexus Base：同 Base 应用 create_all 自动建表；独立 Base 应用在初始化段
调 ensure_job_queue 补建。局级去重靠部分唯一索引（仅活跃态参与），进程崩溃后
约束依然在，天然跨进程、跨重启一致。available_at 承载「延迟可见/退避」调度。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from nexus.database import Base
from nexus.utils.time import TimeUtils

JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED = "failed"
JOB_CANCELLED = "cancelled"
ACTIVE_STATES = (JOB_QUEUED, JOB_RUNNING)
FINISHED_STATES = (JOB_DONE, JOB_FAILED, JOB_CANCELLED)

ERROR_MAX_CHARS = 2000


@dataclass(frozen=True)
class Job:
    id: int
    queue: str
    kind: str
    payload: dict[str, object]
    attempt: int
    max_attempts: int


class JobRecord(Base):
    __tablename__ = "nexus_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    queue: Mapped[str] = mapped_column(String(40), default="")
    kind: Mapped[str] = mapped_column(String(60), default="")
    dedup_key: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    result_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(String(16), default=JOB_QUEUED)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    claimed_by: Mapped[str] = mapped_column(String(60), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    available_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: TimeUtils.now_utc_naive())
    enqueued_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: TimeUtils.now_utc_naive())
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: TimeUtils.now_utc_naive())

    __table_args__ = (
        Index("ix_nexus_jobs_pick", "queue", "state", "available_at", "priority", "id"),
        Index(
            "uq_nexus_jobs_active",
            "queue",
            "dedup_key",
            unique=True,
            sqlite_where=text("state IN ('queued','running')"),
            postgresql_where=text("state IN ('queued','running')"),
        ),
    )


def ensure_job_queue(conn: object) -> None:
    Base.metadata.create_all(bind=conn, tables=[JobRecord.__table__])


def loads_payload(raw: Optional[str]) -> dict[str, object]:
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def job_from_row(row: JobRecord) -> Job:
    return Job(
        id=row.id,
        queue=row.queue,
        kind=row.kind,
        payload=loads_payload(row.payload_json),
        attempt=row.attempt,
        max_attempts=row.max_attempts,
    )
