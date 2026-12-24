"""队列运维/观测面 mixin：陈旧回收、终态修剪、按状态列作业、计数与 stats 快照。

与 queue.py 的主状态机（入队/认领/租约/生命周期）按职责分文件；方法经
JobQueue 继承暴露，消费方仍只用 `JobQueue` 一个类。共享依赖（self.queue /
self._session）由 JobQueue 提供。
"""
from __future__ import annotations

from datetime import timedelta
from typing import Optional, Union

from sqlalchemy import delete, func, or_, select

from nexus.job_queue.models import (
    FINISHED_STATES,
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    JobRecord,
    loads_payload,
)
from nexus.utils.time import TimeUtils


class _OpsMixin:
    queue: str

    async def reset_stale(self, older_than_seconds: int, *, limit: int = 100) -> int:
        now = TimeUtils.now_utc_naive()
        cutoff = now - timedelta(seconds=max(0, int(older_than_seconds)))
        async with self._session() as session:
            rows = (
                await session.execute(
                    select(JobRecord)
                    .where(
                        JobRecord.queue == self.queue,
                        JobRecord.state == JOB_RUNNING,
                        or_(JobRecord.heartbeat_at.is_(None), JobRecord.heartbeat_at < cutoff),
                    )
                    .limit(max(1, int(limit)))
                )
            ).scalars().all()
            for row in rows:
                attempt = int(row.attempt or 0) + 1
                row.attempt = attempt
                row.updated_at = now
                row.available_at = now
                if attempt < int(row.max_attempts or 1):
                    row.state = JOB_QUEUED
                    row.error = "stale reclaim"
                    row.claimed_by = ""
                    row.claimed_at = None
                    row.heartbeat_at = None
                else:
                    row.state = JOB_FAILED
                    row.error = "stale reclaim exceeded max attempts"
            await session.commit()
        return len(rows)

    async def prune(
        self,
        older_than_seconds: int,
        *,
        states: tuple[str, ...] = FINISHED_STATES,
        limit: int = 1000,
    ) -> int:
        now = TimeUtils.now_utc_naive()
        cutoff = now - timedelta(seconds=max(0, int(older_than_seconds)))
        async with self._session() as session:
            stale_ids = (
                await session.execute(
                    select(JobRecord.id)
                    .where(
                        JobRecord.queue == self.queue,
                        JobRecord.state.in_(states),
                        JobRecord.updated_at < cutoff,
                    )
                    .limit(max(1, int(limit)))
                )
            ).scalars().all()
            if not stale_ids:
                return 0
            res = await session.execute(
                delete(JobRecord)
                .where(JobRecord.id.in_(stale_ids))
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return res.rowcount

    async def get(self, job_id: int) -> Optional[dict[str, object]]:
        async with self._session() as session:
            row = await session.get(JobRecord, job_id)
            if row is None:
                return None
            return {
                "id": row.id,
                "queue": row.queue,
                "kind": row.kind,
                "state": row.state,
                "attempt": row.attempt,
                "max_attempts": row.max_attempts,
                "error": row.error,
                "result": loads_payload(row.result_json),
                "available_at": row.available_at,
            }

    async def counts(self) -> dict[str, int]:
        async with self._session() as session:
            rows = (
                await session.execute(
                    select(JobRecord.state, func.count())
                    .where(JobRecord.queue == self.queue)
                    .group_by(JobRecord.state)
                )
            ).all()
        return {str(state): int(count) for state, count in rows}

    async def stats(self) -> dict[str, object]:
        counts = await self.counts()
        now = TimeUtils.now_utc_naive()
        async with self._session() as session:
            oldest = (
                await session.execute(
                    select(func.min(JobRecord.enqueued_at)).where(
                        JobRecord.queue == self.queue, JobRecord.state == JOB_QUEUED)
                )
            ).scalar_one_or_none()
        age = max(0.0, (now - oldest).total_seconds()) if oldest is not None else None
        return {
            "queue": self.queue,
            "counts": counts,
            "queued": counts.get(JOB_QUEUED, 0),
            "running": counts.get(JOB_RUNNING, 0),
            "failed": counts.get(JOB_FAILED, 0),
            "oldest_queued_seconds": age,
        }

    async def list_jobs(
        self,
        state: Optional[Union[str, tuple[str, ...]]] = None,
        *,
        limit: int = 50,
    ) -> list[dict[str, object]]:
        async with self._session() as session:
            stmt = select(JobRecord).where(JobRecord.queue == self.queue)
            if state is not None:
                states = (state,) if isinstance(state, str) else tuple(state)
                stmt = stmt.where(JobRecord.state.in_(states))
            stmt = stmt.order_by(JobRecord.id.desc()).limit(max(1, int(limit)))
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "id": row.id,
                    "kind": row.kind,
                    "state": row.state,
                    "attempt": row.attempt,
                    "max_attempts": row.max_attempts,
                    "claimed_by": row.claimed_by,
                    "error": row.error,
                    "available_at": row.available_at,
                    "enqueued_at": row.enqueued_at,
                    "updated_at": row.updated_at,
                }
                for row in rows
            ]
