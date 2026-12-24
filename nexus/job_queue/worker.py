"""作业消费运行时：并发认领 → 执行 → 完成/失败，带租约心跳、多队列公平调度、审计钩子。

业务只提供一个协程 executor（收 Job 返回可选结果 dict）；重试/心跳/终态由
队列承担。支持单队列或多队列共用一个 worker 进程（加权轮询，按队列天然隔离），
让不同业务共用一批算力。两条语义对齐业界 at-least-once 租约模型：
- 执行中后台按 heartbeat_interval 分组续租；续租失败（0 行=失锁/被取消/被接管）
  立即取消该执行上下文，避免幽灵重跑。
- 优雅停机：停止认领，等在飞收敛；到 deadline 仍未完成则取消并释放租约回各自队列。

可选旁路：metrics（JobMetrics 单例，记 started/succeeded/failed/released/lost 与
成功延迟）、on_success / on_failure 审计回调——回调异常绝不反噬执行主链。
"""
from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Optional, Union

from nexus.job_queue.metrics import JobMetrics
from nexus.job_queue.models import Job
from nexus.job_queue.queue import JobQueue
from nexus.logging import get_logger

logger = get_logger("nexus.job_queue.worker")

Executor = Callable[[Job], Awaitable[Optional[dict[str, object]]]]
SuccessHook = Callable[[Job, Optional[dict[str, object]]], None]
FailureHook = Callable[[Job, str], None]


class JobWorker:
    def __init__(
        self,
        queues: Union[JobQueue, Sequence[JobQueue]],
        executor: Executor,
        *,
        worker_id: Optional[str] = None,
        concurrency: int = 1,
        poll_interval: float = 1.0,
        heartbeat_interval: float = 20.0,
        weights: Optional[dict[str, int]] = None,
        metrics: Optional[JobMetrics] = None,
        on_success: Optional[SuccessHook] = None,
        on_failure: Optional[FailureHook] = None,
    ) -> None:
        self._queues: list[JobQueue] = (
            [queues] if isinstance(queues, JobQueue) else list(queues))
        if not self._queues:
            raise ValueError("JobWorker 至少需要一条队列")
        self._executor = executor
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.concurrency = max(1, int(concurrency))
        self.poll_interval = max(0.05, float(poll_interval))
        self.heartbeat_interval = max(0.05, float(heartbeat_interval))
        self._rotation = self._build_rotation(weights)
        self._cursor = 0
        self._metrics = metrics
        self._on_success = on_success
        self._on_failure = on_failure
        self._draining = False
        self._tasks: set[asyncio.Task[None]] = set()
        self._registry: dict[int, asyncio.Task[None]] = {}
        self._job_queue: dict[int, JobQueue] = {}
        self._runner: Optional[asyncio.Task[None]] = None
        self._beater: Optional[asyncio.Task[None]] = None

    def _build_rotation(self, weights: Optional[dict[str, int]]) -> list[JobQueue]:
        if not weights:
            return list(self._queues)
        rotation: list[JobQueue] = []
        for queue in self._queues:
            share = max(0, int(weights.get(queue.queue, 1)))
            rotation.extend([queue] * share)
        return rotation or list(self._queues)

    def _record(self, event: str, job: Job, latency: float = 0.0, error: str = "") -> None:
        if self._metrics is None:
            return
        try:
            self._metrics.record(event, job.queue, job.kind, latency=latency, error=error)
        except Exception as exc:
            logger.warning("metrics record failed: %s", str(exc)[:160])

    def _safe_hook(self, hook: Optional[Callable[..., None]], *args: object) -> None:
        if hook is None:
            return
        try:
            hook(*args)
        except Exception as exc:
            logger.warning("job hook failed: %s", str(exc)[:160])

    async def _claim_next(self) -> tuple[Optional[Job], Optional[JobQueue]]:
        size = len(self._rotation)
        for offset in range(size):
            queue = self._rotation[(self._cursor + offset) % size]
            job = await queue.claim(self.worker_id)
            if job is not None:
                self._cursor = (self._cursor + offset + 1) % size
                return job, queue
        return None, None

    async def _safe_release(self, queue: JobQueue, job_id: int) -> None:
        try:
            await queue.release(job_id, self.worker_id)
        except Exception as exc:
            logger.warning("release failed id=%s: %s", job_id, str(exc)[:160])

    async def _run_job(self, job: Job, queue: JobQueue) -> None:
        started = time.monotonic()
        self._record("started", job)
        try:
            result = await self._executor(job)
        except asyncio.CancelledError:
            await self._safe_release(queue, job.id)
            self._record("released", job, latency=time.monotonic() - started)
            raise
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "job failed queue=%s id=%s: %s", job.queue, job.id, message[:200])
            await queue.fail(job.id, message, worker_id=self.worker_id)
            self._record("failed", job, latency=time.monotonic() - started,
                         error=type(exc).__name__)
            self._safe_hook(self._on_failure, job, message)
        else:
            await self._complete(job, queue, result, time.monotonic() - started)

    async def _complete(
        self, job: Job, queue: JobQueue, result: Optional[dict[str, object]], latency: float
    ) -> None:
        ok = await queue.complete(job.id, result, worker_id=self.worker_id)
        if ok:
            self._record("succeeded", job, latency=latency)
            self._safe_hook(self._on_success, job, result)
        else:
            self._record("lost", job, latency=latency)

    def _handle(self, job: Job, queue: JobQueue) -> None:
        task: asyncio.Task[None] = asyncio.create_task(self._run_job(job, queue))
        self._tasks.add(task)
        self._registry[job.id] = task
        self._job_queue[job.id] = queue

        def _done(finished: asyncio.Task[None]) -> None:
            self._tasks.discard(finished)
            self._registry.pop(job.id, None)
            self._job_queue.pop(job.id, None)

        task.add_done_callback(_done)

    async def process_one(self) -> bool:
        if self._draining:
            return False
        job, queue = await self._claim_next()
        if job is None or queue is None:
            return False
        await self._run_job(job, queue)
        return True

    async def run_once(self, limit: Optional[int] = None) -> int:
        done = 0
        while limit is None or done < limit:
            if not await self.process_one():
                break
            done += 1
        return done

    async def _heartbeat_loop(self) -> None:
        while not self._draining:
            await asyncio.sleep(self.heartbeat_interval)
            groups: dict[JobQueue, list[int]] = {}
            for job_id in list(self._registry.keys()):
                queue = self._job_queue.get(job_id)
                if queue is not None:
                    groups.setdefault(queue, []).append(job_id)
            for queue, ids in groups.items():
                try:
                    lost = await queue.heartbeat_many(ids, self.worker_id)
                except Exception as exc:
                    logger.warning("heartbeat sweep failed: %s", str(exc)[:160])
                    continue
                for job_id in lost:
                    task = self._registry.get(job_id)
                    if task is not None and not task.done():
                        logger.info(
                            "lease lost, cancelling queue=%s id=%s", queue.queue, job_id)
                        task.cancel()

    async def _loop(self) -> None:
        while not self._draining:
            free = self.concurrency - len(self._tasks)
            claimed = 0
            while free > 0 and not self._draining:
                job, queue = await self._claim_next()
                if job is None or queue is None:
                    break
                self._handle(job, queue)
                free -= 1
                claimed += 1
            await asyncio.sleep(self.poll_interval if claimed == 0 else 0)

    def start(self) -> None:
        if self._runner is None or self._runner.done():
            self._draining = False
            self._runner = asyncio.create_task(self._loop())
            self._beater = asyncio.create_task(self._heartbeat_loop())

    async def stop(self, drain_seconds: float = 30.0) -> None:
        self._draining = True
        for runner in (self._runner, self._beater):
            if runner is not None:
                runner.cancel()
                try:
                    await runner
                except BaseException:
                    pass
        self._runner = None
        self._beater = None
        if self._tasks:
            pending = list(self._tasks)
            _, still = await asyncio.wait(pending, timeout=max(0.0, float(drain_seconds)))
            for task in still:
                task.cancel()
            if still:
                await asyncio.gather(*still, return_exceptions=True)
