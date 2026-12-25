"""作业审计/告警钩子：把 worker 的 on_success/on_failure 接到 nexus 审计与通知。

审计=异步上报 usercenter（`log_audit` 落库）；告警=失败时 `send_admin_email`（可配开关）。
钩子对 JobWorker 是同步签名，内部 fire-and-forget 调度协程——绝不阻塞或反噬执行主链，
且审计/告警各自 try 兜底，任一外部依赖故障只记 warning。
"""
from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Optional

from nexus.audit import log_audit
from nexus.job_queue.models import Job
from nexus.logging import get_logger
from nexus.notify_api import send_admin_email
from nexus.utils.background import spawn_background

logger = get_logger("nexus.job_queue.audit")


def _schedule(coro: "Coroutine[object, object, None]") -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("job audit skipped: no running event loop")
        coro.close()
        return
    spawn_background(coro)


class JobAuditor:
    def __init__(
        self,
        app_code: str,
        *,
        action: str = "job.run",
        alert_on_failure: bool = False,
        alert_app_id: str = "",
        alert_email: str = "",
    ) -> None:
        self._app_code = app_code
        self._action = action
        self._alert_on_failure = alert_on_failure
        self._alert_app_id = alert_app_id or app_code
        self._alert_email = alert_email

    def on_success(self, job: Job, result: Optional[dict[str, object]]) -> None:
        _schedule(self._record(job, "success", ""))

    def on_failure(self, job: Job, error: str) -> None:
        _schedule(self._record(job, "failure", error))

    async def _record(self, job: Job, outcome: str, error: str) -> None:
        detail: dict[str, object] = {
            "queue": job.queue,
            "kind": job.kind,
            "attempt": job.attempt,
            "max_attempts": job.max_attempts,
        }
        if error:
            detail["error"] = error[:500]
        try:
            await log_audit(
                action=f"{self._action}.{outcome}",
                app_code=self._app_code,
                resource_type="job",
                resource_id=str(job.id),
                detail=detail,
                status_code=500 if outcome == "failure" else 200,
            )
        except Exception as exc:
            logger.warning("job audit failed id=%s: %s", job.id, str(exc)[:160])
        if outcome == "failure" and self._alert_on_failure:
            await self._alert(job, error)

    async def _alert(self, job: Job, error: str) -> None:
        try:
            await send_admin_email(
                subject=f"[{self._app_code}] 作业失败 {job.queue}/{job.kind}#{job.id}",
                content=(
                    f"队列 {job.queue} 作业 {job.id}（{job.kind}）"
                    f"第 {job.attempt}/{job.max_attempts} 次执行失败：{error[:300]}"
                ),
                email=self._alert_email,
                app_id=self._alert_app_id,
            )
        except Exception as exc:
            logger.warning("job alert failed id=%s: %s", job.id, str(exc)[:160])
