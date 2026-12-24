"""作业队列维护助手：终态行定时修剪（接 nexus.scheduler 周期任务）。

`make_prune_task` 返回可直接注册到调度器的协程；`register_prune_job` 一行把
某队列的修剪挂成 interval 任务。终态（done/failed/cancelled）超期行清掉，
防队列表无界增长——本底座长期运行的卫生项。
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Optional

from nexus.job_queue.queue import JobQueue
from nexus.logging import get_logger

if TYPE_CHECKING:
    from nexus.scheduler import NexusScheduler

logger = get_logger("nexus.job_queue.maintenance")

PruneTask = Callable[[], Awaitable[int]]


def make_prune_task(
    queue: JobQueue, older_than_seconds: int, *, limit: int = 1000
) -> PruneTask:
    async def _prune() -> int:
        removed = await queue.prune(older_than_seconds, limit=limit)
        if removed:
            logger.info("job queue pruned queue=%s rows=%s", queue.queue, removed)
        return removed

    return _prune


def register_prune_job(
    scheduler: "NexusScheduler",
    queue: JobQueue,
    *,
    older_than_seconds: int,
    minutes: int = 60,
    limit: int = 1000,
    job_id: Optional[str] = None,
) -> str:
    task = make_prune_task(queue, older_than_seconds, limit=limit)
    target = job_id or f"job_queue_prune_{queue.queue}"
    scheduler.add_interval_job(task, target, minutes=max(1, int(minutes)))
    return target
