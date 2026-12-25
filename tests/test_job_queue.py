"""job_queue 原语守底：入队/认领/去重/退避/租约/取消/陈旧回收/修剪/worker 运行时（r352）。"""
import asyncio
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from nexus.job_queue import (
    Job,
    JobAuditor,
    JobMetrics,
    JobQueue,
    JobWorker,
    ensure_job_queue,
    make_prune_task,
    register_prune_job,
)


@pytest_asyncio.fixture()
async def ctx() -> AsyncIterator[tuple[async_sessionmaker, object]]:
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(ensure_job_queue)

    def _source() -> AsyncIterator:
        async def _gen() -> AsyncIterator:
            async with maker() as session:
                yield session
        return _gen()

    yield maker, _source
    await engine.dispose()


def _queue(source: object, name: str = "q", **kwargs: object) -> JobQueue:
    return JobQueue(name, source, **kwargs)


@pytest.mark.asyncio()
async def test_enqueue_claim_complete_roundtrip(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {"a": 1})
    assert isinstance(job_id, int)
    claimed = await q.claim("w1")
    assert claimed is not None and claimed.id == job_id
    assert claimed.payload == {"a": 1} and claimed.kind == "gen"
    assert await q.claim("w2") is None
    assert await q.complete(job_id, {"ok": True}) is True
    row = await q.get(job_id)
    assert row is not None and row["state"] == "done" and row["result"] == {"ok": True}


@pytest.mark.asyncio()
async def test_dedup_active_then_release(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    first = await q.enqueue("gen", {}, dedup_key="g1")
    assert first is not None
    assert await q.enqueue("gen", {}, dedup_key="g1") is None
    await q.claim("w1")
    assert await q.enqueue("gen", {}, dedup_key="g1") is None
    assert await q.complete(first) is True
    redo = await q.enqueue("gen", {}, dedup_key="g1")
    assert redo is not None and redo != first


@pytest.mark.asyncio()
async def test_fail_retries_until_terminal(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {}, max_attempts=2)
    await q.claim("w1")
    assert await q.fail(job_id, "boom") is True
    row = await q.get(job_id)
    assert row is not None and row["state"] == "queued" and row["attempt"] == 1
    await q.claim("w1")
    assert await q.fail(job_id, "boom2") is True
    row = await q.get(job_id)
    assert row is not None and row["state"] == "failed" and row["attempt"] == 2


@pytest.mark.asyncio()
async def test_priority_order(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    low = await q.enqueue("gen", {}, priority=0)
    high = await q.enqueue("gen", {}, priority=5)
    claimed = await q.claim("w1")
    assert claimed is not None and claimed.id == high
    assert claimed.id != low


@pytest.mark.asyncio()
async def test_cancel_prevents_claim(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    assert await q.cancel(job_id) is True
    assert await q.claim("w1") is None
    row = await q.get(job_id)
    assert row is not None and row["state"] == "cancelled"


@pytest.mark.asyncio()
async def test_fail_does_not_revive_cancelled(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {}, max_attempts=5)
    await q.claim("w1")
    assert await q.cancel(job_id) is True
    assert await q.fail(job_id, "boom") is False
    row = await q.get(job_id)
    assert row is not None and row["state"] == "cancelled"


@pytest.mark.asyncio()
async def test_cancel_clears_claim(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    await q.claim("w1")
    assert await q.cancel(job_id) is True
    rows = await q.list_jobs()
    row = next(item for item in rows if item["id"] == job_id)
    assert row["claimed_by"] == ""


@pytest.mark.asyncio()
async def test_reset_stale_requeues(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {}, max_attempts=3)
    await q.claim("w1")
    reclaimed = await q.reset_stale(0)
    assert reclaimed == 1
    row = await q.get(job_id)
    assert row is not None and row["state"] == "queued" and row["attempt"] == 1
    claimed = await q.claim("w2")
    assert claimed is not None and claimed.id == job_id


@pytest.mark.asyncio()
async def test_claim_kinds_filter(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    await q.enqueue("gen", {})
    target = await q.enqueue("resume", {})
    claimed = await q.claim("w1", kinds=("resume",))
    assert claimed is not None and claimed.id == target


@pytest.mark.asyncio()
async def test_enqueue_delay_not_claimable(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    await q.enqueue("gen", {}, delay_seconds=3600)
    assert await q.claim("w1") is None


@pytest.mark.asyncio()
async def test_backoff_delays_retry(ctx) -> None:
    _, source = ctx
    q = _queue(source, base_delay=3600, max_delay=3600)
    job_id = await q.enqueue("gen", {}, max_attempts=3)
    await q.claim("w1")
    assert await q.fail(job_id, "x", worker_id="w1") is True
    row = await q.get(job_id)
    assert row is not None and row["state"] == "queued" and row["attempt"] == 1
    assert await q.claim("w2") is None


@pytest.mark.asyncio()
async def test_complete_requires_owner(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    await q.claim("w1")
    assert await q.complete(job_id, worker_id="w2") is False
    assert await q.complete(job_id, worker_id="w1") is True


@pytest.mark.asyncio()
async def test_heartbeat_many_detects_lost(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    await q.claim("w1")
    assert await q.heartbeat_many([job_id], "w2") == [job_id]
    assert await q.heartbeat_many([job_id], "w1") == []


@pytest.mark.asyncio()
async def test_release_requeues_without_penalty(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    await q.claim("w1")
    assert await q.release(job_id, "w1") is True
    row = await q.get(job_id)
    assert row is not None and row["state"] == "queued" and row["attempt"] == 0
    claimed = await q.claim("w2")
    assert claimed is not None and claimed.id == job_id


@pytest.mark.asyncio()
async def test_prune_finished(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    await q.claim("w1")
    await q.complete(job_id)
    assert await q.prune(0) == 1
    assert await q.get(job_id) is None


@pytest.mark.asyncio()
async def test_stats_snapshot(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    await q.enqueue("gen", {})
    await q.enqueue("gen", {})
    stats = await q.stats()
    assert stats["queue"] == "q" and stats["queued"] == 2 and stats["running"] == 0
    assert stats["oldest_queued_seconds"] is not None


@pytest.mark.asyncio()
async def test_worker_run_once_executes_and_completes(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    await q.enqueue("gen", {"n": 1})
    await q.enqueue("gen", {"n": 2})
    seen: list[int] = []

    async def executor(job: Job) -> dict[str, object]:
        seen.append(job.id)
        return {"done": job.id}

    worker = JobWorker(q, executor, poll_interval=0.01)
    processed = await worker.run_once()
    assert processed == 2 and len(seen) == 2
    counts = await q.counts()
    assert counts.get("done") == 2


@pytest.mark.asyncio()
async def test_worker_failure_lands_terminal(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {}, max_attempts=1)

    async def executor(job: Job) -> dict[str, object]:
        raise RuntimeError("explode")

    worker = JobWorker(q, executor, poll_interval=0.01)
    await worker.run_once()
    row = await q.get(job_id)
    assert row is not None and row["state"] == "failed"
    assert "explode" in str(row["error"])


@pytest.mark.asyncio()
async def test_worker_heartbeat_cancels_on_lease_loss(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def executor(job: Job) -> None:
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    worker = JobWorker(q, executor, poll_interval=0.01, heartbeat_interval=0.05)
    worker.start()
    await asyncio.wait_for(started.wait(), 2)
    await q.cancel(job_id)
    await asyncio.wait_for(cancelled.wait(), 2)
    assert cancelled.is_set()
    await worker.stop(drain_seconds=1)
    row = await q.get(job_id)
    assert row is not None and row["state"] == "cancelled"


@pytest.mark.asyncio()
async def test_worker_graceful_stop_releases(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})

    async def executor(job: Job) -> None:
        await asyncio.sleep(10)

    worker = JobWorker(q, executor, poll_interval=0.01, heartbeat_interval=5)
    worker.start()
    for _ in range(200):
        row = await q.get(job_id)
        if row is not None and row["state"] == "running":
            break
        await asyncio.sleep(0.01)
    await worker.stop(drain_seconds=0.05)
    row = await q.get(job_id)
    assert row is not None and row["state"] == "queued"


@pytest.mark.asyncio()
async def test_enqueue_many_with_dedup(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    ids = await q.enqueue_many([
        {"kind": "gen", "payload": {"n": 1}},
        {"kind": "gen", "payload": {"n": 2}, "dedup_key": "d"},
    ])
    assert len(ids) == 2 and all(isinstance(item, int) for item in ids)
    dup = await q.enqueue_many([{"kind": "gen", "payload": {}, "dedup_key": "d"}])
    assert dup == [None]


@pytest.mark.asyncio()
async def test_enqueue_many_intra_batch_dedup(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    ids = await q.enqueue_many([
        {"kind": "gen", "payload": {}, "dedup_key": "x"},
        {"kind": "gen", "payload": {}, "dedup_key": "x"},
        {"kind": "gen", "payload": {}},
    ])
    assert isinstance(ids[0], int) and ids[1] is None and isinstance(ids[2], int)
    counts = await q.counts()
    assert counts.get("queued") == 2


@pytest.mark.asyncio()
async def test_list_jobs_by_state(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    await q.enqueue("gen", {})
    await q.enqueue("resume", {})
    rows = await q.list_jobs()
    assert len(rows) == 2
    only = await q.list_jobs(state="queued")
    assert len(only) == 2 and {row["kind"] for row in only} == {"gen", "resume"}


@pytest.mark.asyncio()
async def test_multi_queue_worker_fair_rotation(ctx) -> None:
    _, source = ctx
    qa = _queue(source, "a")
    qb = _queue(source, "b")
    await qa.enqueue("gen", {})
    await qb.enqueue("gen", {})
    seen: list[str] = []

    async def executor(job: Job) -> None:
        seen.append(job.queue)

    worker = JobWorker([qa, qb], executor, poll_interval=0.01)
    processed = await worker.run_once()
    assert processed == 2 and set(seen) == {"a", "b"}


@pytest.mark.asyncio()
async def test_job_metrics_snapshot(ctx) -> None:
    metrics = JobMetrics()
    metrics.record("started", "q", "gen")
    metrics.record("succeeded", "q", "gen", latency=0.5)
    snap = metrics.snapshot()
    assert snap["totals"]["started"] == 1 and snap["totals"]["succeeded"] == 1
    assert snap["avg_success_latency_ms"] == 500.0
    assert snap["by_queue"]["q"]["succeeded"] == 1
    assert snap["by_kind"]["gen"]["started"] == 1


@pytest.mark.asyncio()
async def test_worker_hooks_and_metrics(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    good = await q.enqueue("gen", {"bad": False})
    bad = await q.enqueue("gen", {"bad": True}, max_attempts=1)
    metrics = JobMetrics()
    succeeded: list[int] = []
    failed: list[tuple[int, str]] = []

    async def executor(job: Job) -> dict[str, object]:
        if job.payload.get("bad"):
            raise RuntimeError("boom")
        return {"ok": True}

    worker = JobWorker(
        q,
        executor,
        poll_interval=0.01,
        metrics=metrics,
        on_success=lambda job, result: succeeded.append(job.id),
        on_failure=lambda job, error: failed.append((job.id, error)),
    )
    await worker.run_once()
    assert succeeded == [good]
    assert len(failed) == 1 and failed[0][0] == bad and "boom" in failed[0][1]
    totals = metrics.snapshot()["totals"]
    assert totals.get("started") == 2 and totals.get("succeeded") == 1
    assert totals.get("failed") == 1


@pytest.mark.asyncio()
async def test_make_prune_task(ctx) -> None:
    _, source = ctx
    q = _queue(source)
    job_id = await q.enqueue("gen", {})
    await q.claim("w1")
    await q.complete(job_id)
    task = make_prune_task(q, 0)
    assert await task() == 1
    assert await q.get(job_id) is None


@pytest.mark.asyncio()
async def test_register_prune_job(ctx) -> None:
    _, source = ctx
    q = _queue(source)

    class FakeScheduler:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int]] = []

        def add_interval_job(self, func: object, job_id: str, minutes: int = 0, **kwargs: object) -> None:
            self.calls.append((job_id, minutes))

    scheduler = FakeScheduler()
    target = register_prune_job(scheduler, q, older_than_seconds=0, minutes=30)
    assert target == "job_queue_prune_q"
    assert scheduler.calls == [(target, 30)]


@pytest.mark.asyncio()
async def test_job_metrics_latency_percentile(ctx) -> None:
    metrics = JobMetrics()
    for latency in (0.005, 0.02, 0.5):
        metrics.record("succeeded", "q", "gen", latency=latency)
    snap = metrics.snapshot()
    assert set(snap["latency_ms"]["buckets"].keys()) == {"5", "25", "500"}
    assert snap["latency_ms"]["p95"] > 100
    assert snap["latency_ms"]["p50"] > 0
    assert "q" in snap["by_queue_latency"]


@pytest.mark.asyncio()
async def test_job_auditor_dispatch(ctx, monkeypatch) -> None:
    import nexus.job_queue.audit as audit_mod

    recorded: list[tuple[str, str, str]] = []

    async def fake_log_audit(**kwargs: object) -> bool:
        recorded.append(
            ("audit", str(kwargs.get("action")), str(kwargs.get("resource_id"))))
        return True

    async def fake_send_admin_email(**kwargs: object) -> dict[str, object]:
        recorded.append(("alert", str(kwargs.get("subject")), ""))
        return {"status": "sent"}

    monkeypatch.setattr(audit_mod, "log_audit", fake_log_audit)
    monkeypatch.setattr(audit_mod, "send_admin_email", fake_send_admin_email)
    auditor = JobAuditor("arcade", alert_on_failure=True)
    ok_job = Job(id=1, queue="q", kind="gen", payload={}, attempt=1, max_attempts=3)
    bad_job = Job(id=2, queue="q", kind="gen", payload={}, attempt=1, max_attempts=3)
    auditor.on_success(ok_job, None)
    auditor.on_failure(bad_job, "boom")
    await asyncio.sleep(0.05)
    audits = [item for item in recorded if item[0] == "audit"]
    assert ("audit", "job.run.success", "1") in audits
    assert ("audit", "job.run.failure", "2") in audits
    assert any(item[0] == "alert" and "2" in item[1] for item in recorded)


@pytest.mark.asyncio()
async def test_ensure_job_queue_idempotent() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(ensure_job_queue)
        async with engine.begin() as conn:
            await conn.run_sync(ensure_job_queue)
    finally:
        await engine.dispose()
