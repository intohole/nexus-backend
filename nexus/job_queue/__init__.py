"""通用持久化作业队列中间件：队列状态机 + 消费运行时 + 指标 + 维护助手。

不建业务表逻辑、不碰业务数据：队列行模型（JobRecord）与建表辅助随 import 提供，
作业执行、去重键、重试次数、优先级、退避参数全部由消费方注入。
"""
from nexus.job_queue.audit import JobAuditor
from nexus.job_queue.maintenance import PruneTask, make_prune_task, register_prune_job
from nexus.job_queue.metrics import JobMetrics, get_job_metrics
from nexus.job_queue.models import (
    ACTIVE_STATES,
    FINISHED_STATES,
    JOB_CANCELLED,
    JOB_DONE,
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    Job,
    JobRecord,
    ensure_job_queue,
)
from nexus.job_queue.queue import JobQueue, SessionSource
from nexus.job_queue.worker import Executor, FailureHook, JobWorker, SuccessHook

__all__ = [
    "ACTIVE_STATES",
    "FINISHED_STATES",
    "JOB_CANCELLED",
    "JOB_DONE",
    "JOB_FAILED",
    "JOB_QUEUED",
    "JOB_RUNNING",
    "Executor",
    "FailureHook",
    "Job",
    "JobAuditor",
    "JobMetrics",
    "JobQueue",
    "JobRecord",
    "JobWorker",
    "PruneTask",
    "SessionSource",
    "SuccessHook",
    "ensure_job_queue",
    "get_job_metrics",
    "make_prune_task",
    "register_prune_job",
]
