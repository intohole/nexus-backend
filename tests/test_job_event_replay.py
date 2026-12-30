"""Exercise task-owned replay independently of the connection lifetime."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing

import pytest

from nexus.scheduler import JobManager
from nexus.streaming import sse_data_line


async def persist(job_id: int, owner: str, event: dict[str, object]) -> None:
    return None


@pytest.mark.asyncio
async def test_resume_replays_missed_frames_and_terminal_without_running_twice() -> None:
    allow = asyncio.Event()
    started = 0

    async def run() -> AsyncIterator[dict[str, object]]:
        nonlocal started
        started += 1
        yield {"type": "page", "index": 1}
        await allow.wait()
        yield {"type": "page", "index": 2}
        yield {"type": "confirm", "data": {"note": "Choose"}}

    manager = JobManager(replay=True)
    assert manager.submit(7, "owner", run, persist, terminal_types=("confirm",))
    subscription = manager.open_replay(7, "owner")
    assert subscription is not None
    async with aclosing(subscription.events()) as events:
        cursor, first = await asyncio.wait_for(anext(events), timeout=1)
    assert first == {"type": "page", "index": 1}

    allow.set()
    async with asyncio.timeout(1):
        while manager.is_running(7):
            await asyncio.sleep(0)
    resumed = manager.open_replay(7, "owner", cursor)
    assert resumed is not None
    async with asyncio.timeout(1):
        remaining = [event async for _, event in resumed.events()]
    assert remaining == [{"type": "page", "index": 2}, {"type": "confirm", "data": {"note": "Choose"}}]
    assert started == 1


@pytest.mark.asyncio
async def test_an_old_run_cursor_cannot_attach_to_a_new_run_or_other_owner() -> None:
    async def run() -> AsyncIterator[dict[str, object]]:
        yield {"type": "done"}

    manager = JobManager(replay=True)
    assert manager.submit(7, "owner", run, persist)
    first = manager.open_replay(7, "owner")
    assert first is not None
    async with asyncio.timeout(1):
        [(cursor, _)] = [item async for item in first.events()]
    assert manager.open_replay(7, "other") is None
    assert manager.submit(7, "owner", run, persist)
    assert manager.open_replay(7, "owner", cursor) is None
    second = manager.open_replay(7, "owner")
    assert second is not None
    async with asyncio.timeout(1):
        [(next_cursor, _)] = [item async for item in second.events()]
    assert next_cursor != cursor


def test_sse_data_line_can_encode_a_safe_event_id() -> None:
    assert sse_data_line({"type": "done"}, event_id="run:3") == 'id: run:3\ndata: {"type": "done"}\n\n'
    with pytest.raises(ValueError):
        sse_data_line({"type": "done"}, event_id="run\ndata: unexpected")


@pytest.mark.asyncio
async def test_evicted_cursor_is_not_silently_advanced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nexus.job_event_replay.MAX_EVENTS", 2)

    async def run() -> AsyncIterator[dict[str, object]]:
        yield {"type": "page", "index": 1}
        yield {"type": "page", "index": 2}
        yield {"type": "done"}

    manager = JobManager(replay=True)
    assert manager.submit(7, "owner", run, persist)
    cursor = manager.replay_cursor(7, "owner")
    assert cursor is not None
    async with asyncio.timeout(1):
        while manager.is_running(7):
            await asyncio.sleep(0)
    assert manager.open_replay(7, "owner", cursor) is None
    resumed = manager.open_replay(7, "owner", cursor.removesuffix(":0") + ":1")
    assert resumed is not None
    assert [event async for _, event in resumed.events()] == [{"type": "page", "index": 2}, {"type": "done"}]


@pytest.mark.asyncio
async def test_natural_eof_without_terminal_is_replayed_as_failure() -> None:
    async def run() -> AsyncIterator[dict[str, object]]:
        yield {"type": "page", "index": 1}

    manager = JobManager(replay=True)
    assert manager.submit(7, "owner", run, persist)
    subscription = manager.open_replay(7, "owner")
    assert subscription is not None
    async with asyncio.timeout(1):
        events = [event async for _, event in subscription.events()]
    assert [event["type"] for event in events] == ["page", "error"]
    assert events[-1]["errcode"] == "job_incomplete"
