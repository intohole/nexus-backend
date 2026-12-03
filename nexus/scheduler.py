"""调度器抽象：AsyncIOScheduler(事件循环内) 与 BackgroundScheduler(线程) 两种模式。

- NexusScheduler       : async 任务调度（asyncio 事件循环内执行）
- NexusThreadScheduler : 同步/阻塞型周期任务调度（后台线程，不阻塞事件循环）
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Awaitable, Callable, Optional, Union

from nexus.logging import get_logger
from nexus.scheduler_gate import GateDecision, log_gate_refusal, scheduler_gate

if TYPE_CHECKING:
    from nexus.scheduler_thread import NexusThreadScheduler, get_thread_scheduler

logger = get_logger("nexus.scheduler")

try:
    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    _HAS_APSCHEDULER = True
except ImportError:
    _HAS_APSCHEDULER = False
    AsyncIOScheduler = None
    BackgroundScheduler = None
    IntervalTrigger = None
    CronTrigger = None

CoroFunc = Callable[..., Awaitable[object]]
SyncFunc = Callable[..., object]


def sanitize_job_kwargs(kwargs: dict[str, object], job_id: str) -> dict[str, object]:
    """next_run_time=None 在 APScheduler 语义是「暂停」而非「首轮延后」。

    调用方传 None（多误以为等于延后首轮）时弹出该键回落默认调度：
    interval=now+interval、cron=下一触发点；确需延后请传显式 datetime。
    键不存在（绝大多数注册形态）零告警（r224：.get 缺省 None 会全体 interval
    job 每次注册都刷 warning 噪声）。
    """
    if "next_run_time" in kwargs and kwargs["next_run_time"] is None:
        kwargs.pop("next_run_time", None)
        logger.warning(
            f"Job '{job_id}': next_run_time=None 语义为「暂停」已弹出回落默认调度；"
            "确需延后首轮请传显式 datetime"
        )
    return kwargs


class NexusScheduler:
    _instance: Optional["NexusScheduler"] = None
    _scheduler: Optional[object] = None

    def __init__(self) -> None:
        self._jobs: dict[str, str] = {}
        self.gate: Optional[GateDecision] = None

    @classmethod
    def get_instance(cls) -> "NexusScheduler":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _ensure_scheduler(self) -> object:
        if not _HAS_APSCHEDULER:
            raise RuntimeError(
                "APScheduler is not installed. Run: pip install apscheduler"
            )
        if self._scheduler is None:
            self._scheduler = AsyncIOScheduler()
            self._scheduler.add_listener(self._on_error, EVENT_JOB_ERROR | EVENT_JOB_MISSED)
        return self._scheduler

    def _on_error(self, event: object) -> None:
        job_id = getattr(event, "job_id", "unknown")
        exception = getattr(event, "exception", None)
        if exception:
            logger.error(f"Job '{job_id}' failed: {exception}", exc_info=exception)
        else:
            logger.warning(f"Job '{job_id}' missed its schedule")

    def add_interval_job(
        self,
        func: Union[CoroFunc, SyncFunc],
        job_id: str,
        minutes: Optional[int] = None,
        hours: Optional[int] = None,
        seconds: Optional[int] = None,
        **kwargs: object,
    ) -> str:
        scheduler = self._ensure_scheduler()
        interval_seconds = seconds or 0
        interval_minutes = minutes or 0
        interval_hours = hours or 0

        if not interval_seconds and not interval_minutes and not interval_hours:
            raise ValueError("At least one of seconds/minutes/hours must be specified")

        trigger = IntervalTrigger(
            seconds=interval_seconds,
            minutes=interval_minutes,
            hours=interval_hours,
        )
        kwargs = sanitize_job_kwargs(kwargs, job_id)
        scheduler.add_job(
            func, trigger=trigger, id=job_id, replace_existing=True, **kwargs
        )
        self._jobs[job_id] = "interval"
        logger.info(
            f"Registered interval job '{job_id}': "
            f"{interval_hours}h {interval_minutes}m {interval_seconds}s"
        )
        return job_id

    def add_cron_job(
        self,
        func: Union[CoroFunc, SyncFunc],
        job_id: str,
        hour: Optional[int] = None,
        minute: Optional[int] = None,
        day: Optional[int] = None,
        day_of_week: Optional[str] = None,
        expr: Optional[str] = None,
        timezone: Optional[str] = None,
        **kwargs: object,
    ) -> str:
        scheduler = self._ensure_scheduler()
        if expr is not None:
            trigger = CronTrigger.from_crontab(expr, timezone=timezone or "Asia/Shanghai")
        else:
            trigger_kwargs: dict[str, object] = {}
            if hour is not None:
                trigger_kwargs["hour"] = hour
            if minute is not None:
                trigger_kwargs["minute"] = minute
            if day is not None:
                trigger_kwargs["day"] = day
            if day_of_week is not None:
                trigger_kwargs["day_of_week"] = day_of_week
            trigger = CronTrigger(**trigger_kwargs)
        # 墙钟对齐的意义在部署重启后依然成立：默认给 6h misfire 容忍 + 合并补跑，
        # 停机跨过触发点的 job 恢复后立即补跑一次，而不是默认 1s 容忍直接丢弃等下个周期。
        kwargs = sanitize_job_kwargs(kwargs, job_id)
        kwargs.setdefault("misfire_grace_time", 6 * 3600)
        kwargs.setdefault("coalesce", True)
        scheduler.add_job(
            func, trigger=trigger, id=job_id, replace_existing=True, **kwargs
        )
        self._jobs[job_id] = "cron"
        logger.info(f"Registered cron job '{job_id}': {expr or trigger}")
        return job_id

    def remove_job(self, job_id: str) -> bool:
        if self._scheduler is None:
            self._jobs.pop(job_id, None)
            return False
        try:
            self._scheduler.remove_job(job_id)
            self._jobs.pop(job_id, None)
            logger.info(f"Removed job '{job_id}'")
            return True
        except Exception:
            return False

    def list_jobs(self) -> dict[str, str]:
        return dict(self._jobs)

    def start(self, mode: Optional[str] = None) -> None:
        """启动调度。mode 见 nexus.scheduler_gate（auto/gated/off）；门禁拒绝时不启动且留痕于 self.gate。"""
        self.gate = scheduler_gate(mode)
        if not self.gate.allowed:
            log_gate_refusal(logger, self.gate, "NexusScheduler")
            return
        if self._scheduler is None:
            logger.info("No jobs registered, scheduler not started")
            return
        if not self._scheduler.running:
            self._scheduler.start()
            logger.info(f"Scheduler started with {len(self._jobs)} jobs")
        else:
            logger.info("Scheduler already running")

    @property
    def gate_reason(self) -> str:
        if self.gate is None:
            return "not-started"
        return f"{self.gate.mode}:{self.gate.reason}"

    def shutdown(self, wait: bool = True) -> None:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=wait)
            logger.info("Scheduler shutdown complete")

    @property
    def running(self) -> bool:
        if self._scheduler is None:
            return False
        return self._scheduler.running


def get_scheduler() -> NexusScheduler:
    return NexusScheduler.get_instance()
from nexus.scheduler_jobs import JobManager  # noqa: E402


def __getattr__(name: str):
    if name in ("NexusThreadScheduler", "get_thread_scheduler"):
        from nexus import scheduler_thread

        return getattr(scheduler_thread, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "NexusScheduler", "NexusThreadScheduler",
    "get_scheduler", "get_thread_scheduler", "JobManager",
]
