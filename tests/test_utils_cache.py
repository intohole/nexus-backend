import asyncio

import pytest

from nexus.utils.cache import MemoryCache


def _make_cache() -> MemoryCache:
    return MemoryCache(max_size=100)


@pytest.mark.asyncio
async def test_invalidate_prefix_deletes_only_matching_keys():
    cache = _make_cache()
    await cache.set("ns1:g:k1", "v1", ttl=60)
    await cache.set("ns1:g:k2", "v2", ttl=60)
    await cache.set("ns2:g:k1", "v3", ttl=60)

    removed = await cache.invalidate("ns1:")

    assert removed == 2
    assert await cache.get_or_none("ns1:g:k1") is None
    assert await cache.get_or_none("ns1:g:k2") is None
    assert await cache.get_or_none("ns2:g:k1") == "v3"


@pytest.mark.asyncio
async def test_invalidate_prefix_returns_zero_when_no_match():
    cache = _make_cache()
    await cache.set("other:key", "v", ttl=60)
    assert await cache.invalidate("missing:") == 0
    assert await cache.get_or_none("other:key") == "v"


@pytest.mark.asyncio
async def test_invalidate_prefix_ignores_expired_entries():
    cache = _make_cache()
    await cache.set("ns:k", "v", ttl=0)
    await cache.set("ns:k2", "v2", ttl=0)
    removed = await cache.invalidate("ns:")
    assert removed == 2


@pytest.mark.asyncio
async def test_invalidate_prefix_is_atomic_under_concurrency():
    cache = _make_cache()
    for i in range(20):
        await cache.set(f"ns:k{i}", i, ttl=60)

    async def _writer() -> None:
        for i in range(20, 30):
            await cache.set(f"ns:k{i}", i, ttl=60)

    removed, _ = await asyncio.gather(cache.invalidate("ns:"), _writer())
    assert removed == 20
    remaining = [k for k in (f"ns:k{i}" for i in range(20, 30)) if await cache.get_or_none(k) is not None]
    assert len(remaining) == 10


@pytest.mark.asyncio
async def test_invalidate_coexists_with_lru_eviction_boundary():
    cache = MemoryCache(max_size=3)
    await cache.set("ns:a", 1, ttl=60)
    await cache.set("ns:b", 2, ttl=60)
    await cache.set("x:c", 3, ttl=60)
    await cache.set("x:d", 4, ttl=60)

    removed = await cache.invalidate("ns:")
    assert removed == 1
    assert await cache.get_or_none("ns:a") is None
    assert await cache.get_or_none("ns:b") is None
    assert await cache.get_or_none("x:c") == 3
    assert await cache.get_or_none("x:d") == 4
