from __future__ import annotations

import asyncio

import pytest

from nexus.utils.locks import KeyedLocks


@pytest.mark.asyncio
async def test_slot_serializes_critical_section():
    registry = KeyedLocks()
    counter = 0

    async def bump() -> None:
        nonlocal counter
        async with registry.slot("k"):
            current = counter
            await asyncio.sleep(0.01)
            counter = current + 1

    await asyncio.gather(*(bump() for _ in range(8)))
    assert counter == 8


@pytest.mark.asyncio
async def test_lock_for_same_key_same_object():
    registry = KeyedLocks()
    locks = await asyncio.gather(*(registry.lock_for("u1") for _ in range(8)))
    assert len(set(map(id, locks))) == 1


@pytest.mark.asyncio
async def test_slot_evicts_unreferenced_beyond_max_keys():
    registry = KeyedLocks(max_keys=3)
    for key in ("a", "b", "c"):
        async with registry.slot(key):
            pass
    assert set(registry._locks) == {"a", "b", "c"}
    async with registry.slot("d"):
        pass
    assert set(registry._locks) == {"b", "c", "d"}


@pytest.mark.asyncio
async def test_eviction_never_removes_held_or_waited_locks():
    registry = KeyedLocks(max_keys=2)
    release = asyncio.Event()
    entered = asyncio.Event()

    async def holder() -> None:
        async with registry.slot("held"):
            entered.set()
            await release.wait()

    task = asyncio.create_task(holder())
    await entered.wait()

    for key in ("x1", "x2", "x3", "x4"):
        async with registry.slot(key):
            pass

    assert "held" in registry._locks
    held_lock = registry._locks["held"]

    release.set()
    await task

    counter = 0

    async def contend() -> None:
        nonlocal counter
        async with registry.slot("held"):
            counter += 1

    await asyncio.gather(*(contend() for _ in range(3)))
    assert counter == 3
    assert registry._locks["held"] is held_lock


@pytest.mark.asyncio
async def test_unbounded_mode_never_evicts():
    registry = KeyedLocks()
    for key in range(10):
        async with registry.slot(key):
            pass
    assert len(registry._locks) == 10
