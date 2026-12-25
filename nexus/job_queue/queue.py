"""跨进程作业队列主状态机：租约认领 / 心跳续租 / 退避重试 / 取消 / 入队。

会话来源由消费方注入（与 nexus.usage_ledger 同款 SessionSource），中间件只做
队列状态机，不建业务逻辑。语义为 at-least-once：租约（claimed_by + 心跳）保证
同一时刻只有一方执行，续租失败即视为失锁（消费方应取消执行上下文）。

认领用「选 id → 条件 UPDATE 判 rowcount」两段式：SQLite 写串行保证并发下只有
一方成功，单 worker 与多 worker 通用（换 Postgres 时该索引与语义同样成立）。
退避用 available_at 承载：失败按 base_delay × 2^(attempt-1) 且夹 max_delay、
可选抖动，未到 available_at 不被认领。

运维/观测面（陈旧回收、修剪、get/counts/stats/list_jobs）见 queue_ops.py mixin。
"""
from __future__ import annotations

import json
import random
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import aclosing, asynccontextmanager
from datetime import timedelta
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexus.job_queue.models import (
    ACTIVE_STATES,
    ERROR_MAX_CHARS,
    JOB_CANCELLED,
    JOB_DONE,
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    Job,
    JobRecord,
    job_from_row,
)
from nexus.job_queue.queue_ops import _OpsMixin
from nexus.logging import get_logger
from nexus.utils.time import TimeUtils

logger = get_logger("nexus.job_queue")

SessionSource = Callable[[], AsyncIterator[AsyncSession]]


class JobQueue(_OpsMixin):
    def __init__(
        self,
        queue: str,
        get_session: SessionSource,
        *,
        base_delay: float = 0.0,
        max_delay: Optional[float] = None,
        jitter: float = 0.0,
    ) -> None:
        self.queue = queue
        self._get_session = get_session
        self._base_delay = max(0.0, float(base_delay))
        self._max_delay = None if max_delay is None else max(0.0, float(max_delay))
        self._jitter = max(0.0, min(1.0, float(jitter)))

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[AsyncSession]:
        async with aclosing(self._get_session()) as sessions:
            async for session in sessions:
                yield session
                break

    def _backoff(self, attempt: int) -> timedelta:
        if self._base_delay <= 0:
            return timedelta(0)
        seconds = self._base_delay * (2 ** max(0, attempt - 1))
        if self._max_delay is not None:
            seconds = min(seconds, self._max_delay)
        if self._jitter:
            seconds *= 1 + random.random() * self._jitter
        return timedelta(seconds=seconds)

    async def enqueue(
        self,
        kind: str,
        payload: dict[str, object],
        *,
        dedup_key: Optional[str] = None,
        priority: int = 0,
        max_attempts: int = 3,
        delay_seconds: float = 0.0,
    ) -> Optional[int]:
        now = TimeUtils.now_utc_naive()
        available_at = now + timedelta(seconds=max(0.0, float(delay_seconds)))
        async with self._session() as session:
            row = JobRecord(
                queue=self.queue,
                kind=kind,
                dedup_key=dedup_key,
                payload_json=json.dumps(payload or {}, ensure_ascii=False),
                state=JOB_QUEUED,
                priority=int(priority),
                max_attempts=max(1, int(max_attempts)),
                available_at=available_at,
                enqueued_at=now,
                updated_at=now,
            )
            session.add(row)
            try:
                await session.flush()
                job_id = row.id
                await session.commit()
            except IntegrityError:
                await session.rollback()
                logger.info("enqueue dedup hit queue=%s key=%s", self.queue, dedup_key)
                return None
        return job_id

    async def enqueue_many(
        self,
        items: Sequence[dict[str, object]],
        *,
        priority: int = 0,
        max_attempts: int = 3,
        delay_seconds: float = 0.0,
    ) -> list[Optional[int]]:
        now = TimeUtils.now_utc_naive()
        available_at = now + timedelta(seconds=max(0.0, float(delay_seconds)))
        results: list[Optional[int]] = []
        async with self._session() as session:
            for item in items:
                payload = item.get("payload")
                dedup = item.get("dedup_key")
                row = JobRecord(
                    queue=self.queue,
                    kind=str(item.get("kind") or ""),
                    dedup_key=str(dedup) if dedup else None,
                    payload_json=json.dumps(
                        payload if isinstance(payload, dict) else {}, ensure_ascii=False),
                    state=JOB_QUEUED,
                    priority=int(priority),
                    max_attempts=max(1, int(max_attempts)),
                    available_at=available_at,
                    enqueued_at=now,
                    updated_at=now,
                )
                try:
                    async with session.begin_nested():
                        session.add(row)
                        await session.flush()
                    results.append(row.id)
                except IntegrityError:
                    if row in session:
                        session.expunge(row)
                    results.append(None)
            await session.commit()
        return results

    async def claim(
        self, worker_id: str, *, kinds: Optional[tuple[str, ...]] = None
    ) -> Optional[Job]:
        now = TimeUtils.now_utc_naive()
        async with self._session() as session:
            pick = select(JobRecord.id).where(
                JobRecord.queue == self.queue,
                JobRecord.state == JOB_QUEUED,
                JobRecord.available_at <= now,
            )
            if kinds:
                pick = pick.where(JobRecord.kind.in_(kinds))
            pick = pick.order_by(
                JobRecord.priority.desc(),
                JobRecord.available_at.asc(),
                JobRecord.id.asc(),
            ).limit(1)
            job_id = (await session.execute(pick)).scalar_one_or_none()
            if job_id is None:
                return None
            result = await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.state == JOB_QUEUED)
                .values(
                    state=JOB_RUNNING,
                    claimed_by=worker_id,
                    claimed_at=now,
                    heartbeat_at=now,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                await session.rollback()
                return None
            await session.commit()
            row = await session.get(JobRecord, int(job_id))
            return job_from_row(row) if row is not None else None

    async def heartbeat(self, job_id: int, worker_id: str) -> bool:
        now = TimeUtils.now_utc_naive()
        async with self._session() as session:
            result = await session.execute(
                update(JobRecord)
                .where(
                    JobRecord.id == job_id,
                    JobRecord.state == JOB_RUNNING,
                    JobRecord.claimed_by == worker_id,
                )
                .values(heartbeat_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return result.rowcount == 1

    async def heartbeat_many(self, job_ids: Sequence[int], worker_id: str) -> list[int]:
        ids = [int(item) for item in job_ids]
        if not ids:
            return []
        now = TimeUtils.now_utc_naive()
        async with self._session() as session:
            await session.execute(
                update(JobRecord)
                .where(
                    JobRecord.id.in_(ids),
                    JobRecord.state == JOB_RUNNING,
                    JobRecord.claimed_by == worker_id,
                )
                .values(heartbeat_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            alive = set(
                (
                    await session.execute(
                        select(JobRecord.id).where(
                            JobRecord.id.in_(ids),
                            JobRecord.state == JOB_RUNNING,
                            JobRecord.claimed_by == worker_id,
                        )
                    )
                ).scalars().all()
            )
        return [item for item in ids if item not in alive]

    async def complete(
        self,
        job_id: int,
        result: Optional[dict[str, object]] = None,
        *,
        worker_id: Optional[str] = None,
    ) -> bool:
        now = TimeUtils.now_utc_naive()
        async with self._session() as session:
            values: dict[str, object] = {"state": JOB_DONE, "updated_at": now}
            if result is not None:
                values["result_json"] = json.dumps(result, ensure_ascii=False)
            conditions = [JobRecord.id == job_id, JobRecord.state == JOB_RUNNING]
            if worker_id is not None:
                conditions.append(JobRecord.claimed_by == worker_id)
            res = await session.execute(
                update(JobRecord)
                .where(*conditions)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return res.rowcount == 1

    async def fail(
        self,
        job_id: int,
        error: str,
        *,
        worker_id: Optional[str] = None,
        retry: bool = True,
    ) -> bool:
        now = TimeUtils.now_utc_naive()
        error_text = str(error or "")[:ERROR_MAX_CHARS]
        async with self._session() as session:
            row = await session.get(JobRecord, job_id)
            if row is None:
                return False
            if worker_id is not None and row.claimed_by != worker_id:
                return False
            if row.state != JOB_RUNNING:
                return False
            attempt = int(row.attempt or 0) + 1
            row.attempt = attempt
            row.error = error_text
            row.updated_at = now
            if retry and attempt < int(row.max_attempts or 1):
                row.state = JOB_QUEUED
                row.claimed_by = ""
                row.claimed_at = None
                row.heartbeat_at = None
                row.available_at = now + self._backoff(attempt)
            else:
                row.state = JOB_FAILED
            await session.commit()
        return True

    async def release(self, job_id: int, worker_id: str) -> bool:
        now = TimeUtils.now_utc_naive()
        async with self._session() as session:
            res = await session.execute(
                update(JobRecord)
                .where(
                    JobRecord.id == job_id,
                    JobRecord.state == JOB_RUNNING,
                    JobRecord.claimed_by == worker_id,
                )
                .values(
                    state=JOB_QUEUED,
                    claimed_by="",
                    claimed_at=None,
                    heartbeat_at=None,
                    available_at=now,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return res.rowcount == 1

    async def cancel(self, job_id: int) -> bool:
        now = TimeUtils.now_utc_naive()
        async with self._session() as session:
            res = await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.state.in_(ACTIVE_STATES))
                .values(
                    state=JOB_CANCELLED,
                    claimed_by="",
                    claimed_at=None,
                    heartbeat_at=None,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return res.rowcount == 1
