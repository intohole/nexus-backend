"""S248 残影守底: gated 未启动态 remove_job 必须清 _jobs 登记面(撤修复必红)。

真雷形态: NexusScheduler/ThreadScheduler.remove_job 在 _scheduler is None
(gated 拒绝启动/未 start)分支直接 return False, 不 pop self._jobs —— 登记面
残影导致 list_jobs() 报告已删 job、start() 计数虚高(fleet_probe.stop 场景实锚)。
"""
from __future__ import annotations

import pytest

from nexus.scheduler import NexusScheduler, get_scheduler
from nexus.scheduler_thread import NexusThreadScheduler, get_thread_scheduler


@pytest.fixture(autouse=True)
def _fresh_singletons() -> None:
    NexusScheduler._instance = None
    NexusThreadScheduler._instance = None
    yield
    NexusScheduler._instance = None
    NexusThreadScheduler._instance = None


def test_nexus_remove_job_after_shutdown_clears_registry() -> None:
    sched = get_scheduler()
    sched.add_cron_job(lambda: None, job_id="s248-ghost", hour=3, minute=0)
    assert "s248-ghost" in sched.list_jobs()
    sched._scheduler = None
    assert not sched.running
    sched.remove_job("s248-ghost")
    assert "s248-ghost" not in sched.list_jobs()


def test_thread_remove_job_after_shutdown_clears_registry() -> None:
    sched: NexusThreadScheduler = get_thread_scheduler()
    sched.add_interval_job(lambda: None, job_id="s248-ghost-thread", minutes=30)
    assert "s248-ghost-thread" in sched.list_jobs()
    sched._scheduler = None
    sched.remove_job("s248-ghost-thread")
    assert "s248-ghost-thread" not in sched.list_jobs()
