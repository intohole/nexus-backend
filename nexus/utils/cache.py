"""进程内缓存原语：异步 MemoryCache 与线程安全同步 SyncTTLCache。"""
from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from typing import Awaitable, Callable, Generic, Hashable, Optional, TypeVar

_MISSING: object = object()

T = TypeVar("T")


class MemoryCache:
    def __init__(self, max_size: int = 1000) -> None:
        self._cache: OrderedDict[str, tuple[object, float, float, int]] = OrderedDict()
        self._max_size: int = max_size
        self._lock: asyncio.Lock = asyncio.Lock()

    async def get(self, key: str) -> object:
        async with self._lock:
            if key not in self._cache:
                return _MISSING
            value, expire_at, _created_at, _ttl = self._cache[key]
            if expire_at > 0 and time.time() > expire_at:
                del self._cache[key]
                return _MISSING
            self._cache.move_to_end(key)
            return value

    async def get_or_none(self, key: str) -> object:
        value: object = await self.get(key)
        return None if value is _MISSING else value

    async def set(self, key: str, value: object, ttl: int = 0) -> None:
        async with self._lock:
            now: float = time.time()
            expire_at: float = now + ttl if ttl > 0 else 0
            self._cache[key] = (value, expire_at, now, ttl)
            self._cache.move_to_end(key)
            while len(self._cache) > self._max_size:
                self._cache.popitem(last=False)

    async def delete(self, key: str) -> bool:
        async with self._lock:
            if key in self._cache:
                del self._cache[key]
                return True
            return False

    async def clear(self) -> None:
        async with self._lock:
            self._cache.clear()

    async def exists(self, key: str) -> bool:
        async with self._lock:
            if key not in self._cache:
                return False
            _, expire_at, _created_at, _ttl = self._cache[key]
            if expire_at > 0 and time.time() > expire_at:
                del self._cache[key]
                return False
            return True

    async def peek(self, key: str) -> object:
        async with self._lock:
            if key not in self._cache:
                return _MISSING
            value, expire_at, _created_at, _ttl = self._cache[key]
            if expire_at > 0 and time.time() > expire_at:
                del self._cache[key]
                return _MISSING
            return value

    async def get_entry(self, key: str) -> Optional[dict[str, object]]:
        async with self._lock:
            if key not in self._cache:
                return None
            value, expire_at, created_at, ttl = self._cache[key]
            if expire_at > 0 and time.time() > expire_at:
                del self._cache[key]
                return None
            self._cache.move_to_end(key)
            return {
                "value": value,
                "created_at": created_at,
                "expires_at": expire_at,
                "ttl": ttl,
            }

    async def cleanup_expired(self) -> int:
        async with self._lock:
            now: float = time.time()
            expired: list[str] = [k for k, v in self._cache.items() if v[1] > 0 and now > v[1]]
            for k in expired:
                del self._cache[k]
            return len(expired)

    async def invalidate(self, prefix: str) -> int:
        """前缀批量失效，返回清除条数（与 SyncTTLCache.invalidate 对称）。"""
        async with self._lock:
            stale: list[str] = [k for k in self._cache if k.startswith(prefix)]
            for k in stale:
                del self._cache[k]
            return len(stale)

    @property
    def size(self) -> int:
        return len(self._cache)

    async def get_or_set(
        self,
        key: str,
        factory: Callable[[], Awaitable[object]] | Callable[[], object],
        ttl: int = 0,
    ) -> object:
        """获取缓存，如果不存在则调用factory生成并缓存"""
        cached: object = await self.get(key)
        if cached is not _MISSING:
            return cached
        if asyncio.iscoroutinefunction(factory):
            value: object = await factory()
        else:
            value = factory()
        await self.set(key, value, ttl=ttl)
        return value


class SyncTTLCache(Generic[T]):
    """线程安全同步缓存：逐键 TTL + LRU 容量上限。

    与 MemoryCache（asyncio.Lock，限事件循环）不同构：本类用 threading.Lock
    与 monotonic 时钟，供同步路径、线程池与测试上下文使用。get 未命中与
    已过期均返回 default；容量满时先清过期条目再按 LRU 淘汰。

    stale_ttl 启用双层存储：set 同步写 stale 层（TTL=stale_ttl），主层过期
    后 stale_get 仍可在窗内读回旧值，供「查询失败回退上次真值」类消费
    （r292 permissions 降级缓存）。默认 None 不启用，get/set 行为零变化。
    """

    def __init__(self, default_ttl: float = 30.0, max_size: int = 5000, stale_ttl: Optional[float] = None) -> None:
        self._default_ttl: float = default_ttl
        self._stale_ttl: Optional[float] = stale_ttl
        self._max_size: int = max_size
        self._data: OrderedDict[Hashable, tuple[T, float]] = OrderedDict()
        self._stale_data: OrderedDict[Hashable, tuple[T, float]] = OrderedDict()
        self._lock: threading.Lock = threading.Lock()
        self._hits: int = 0
        self._misses: int = 0

    def get(self, key: Hashable, default: Optional[T] = None) -> Optional[T]:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self._misses += 1
                return default
            value, expires = item
            if expires <= time.monotonic():
                del self._data[key]
                self._misses += 1
                return default
            self._data.move_to_end(key)
            self._hits += 1
            return value

    def stale_get(self, key: Hashable, default: Optional[T] = None) -> Optional[T]:
        """读值容忍过期：主层活值优先，未命中再读 stale 层（stale_ttl 窗内
        的过期旧值，超窗即删）。stale_ttl 未启用时等价 get。"""
        with self._lock:
            item = self._data.get(key)
            if item is not None:
                value, expires = item
                if expires > time.monotonic():
                    self._data.move_to_end(key)
                    return value
            if self._stale_ttl is None:
                return default
            item = self._stale_data.get(key)
            if item is None:
                return default
            value, expires = item
            if expires <= time.monotonic():
                del self._stale_data[key]
                return default
            self._stale_data.move_to_end(key)
            return value

    def __getitem__(self, key: Hashable) -> T:
        sentinel: object = object()
        value = self.get(key, sentinel)  # type: ignore[arg-type]
        if value is sentinel:
            raise KeyError(key)
        return value  # type: ignore[return-value]

    def __setitem__(self, key: Hashable, value: T) -> None:
        self.set(key, value)

    def __delitem__(self, key: Hashable) -> None:
        if not self.delete(key):
            raise KeyError(key)

    def __contains__(self, key: object) -> bool:
        sentinel: object = object()
        return self.get(key, sentinel) is not sentinel  # type: ignore[arg-type]

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def keys(self) -> list[Hashable]:
        with self._lock:
            return list(self._data.keys())

    def values(self) -> list[T]:
        with self._lock:
            return [v for v, _ in self._data.values()]

    def items(self) -> list[tuple[Hashable, T]]:
        with self._lock:
            return [(k, v) for k, (v, _) in self._data.items()]

    def pop(self, key: Hashable, default: Optional[T] = None) -> Optional[T]:
        with self._lock:
            item = self._data.pop(key, None)
            self._stale_data.pop(key, None)
        if item is None:
            return default
        value, expires = item
        if expires <= time.monotonic():
            return default
        return value

    def set(self, key: Hashable, value: T, ttl: Optional[float] = None) -> None:
        expires = time.monotonic() + (self._default_ttl if ttl is None else ttl)
        with self._lock:
            if key not in self._data and len(self._data) >= self._max_size:
                self._evict_expired_locked()
            self._data[key] = (value, expires)
            self._data.move_to_end(key)
            while len(self._data) > self._max_size:
                self._data.popitem(last=False)
            if self._stale_ttl is not None:
                self._stale_data[key] = (value, time.monotonic() + self._stale_ttl)
                self._stale_data.move_to_end(key)
                while len(self._stale_data) > self._max_size:
                    self._stale_data.popitem(last=False)

    def delete(self, key: Hashable) -> bool:
        with self._lock:
            found: bool = key in self._data
            self._data.pop(key, None)
            self._stale_data.pop(key, None)
            return found

    def invalidate(self, prefix: Optional[str] = None) -> int:
        """前缀批量失效；prefix 为 None 时清空全量。返回清除条数。"""
        with self._lock:
            if prefix is None:
                count: int = len(self._data)
                self._data.clear()
                self._stale_data.clear()
                return count
            stale: list[Hashable] = [k for k in self._data if isinstance(k, str) and k.startswith(prefix)]
            for k in stale:
                del self._data[k]
                self._stale_data.pop(k, None)
            return len(stale)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._stale_data.clear()

    def cleanup(self) -> int:
        """主动清扫全部过期条目（含 stale 层），返回清除条数。"""
        with self._lock:
            return self._evict_expired_locked() + self._evict_stale_expired_locked()

    def get_or_set(self, key: Hashable, factory: Callable[[], T], ttl: Optional[float] = None) -> T:
        cached = self.get(key, _MISSING)  # type: ignore[arg-type]
        if cached is not _MISSING:
            return cached  # type: ignore[return-value]
        value: T = factory()
        self.set(key, value, ttl=ttl)
        return value

    def size(self) -> int:
        with self._lock:
            return len(self._data)

    @property
    def stats(self) -> dict[str, object]:
        with self._lock:
            total: int = self._hits + self._misses
            return {
                "size": len(self._data),
                "max_size": self._max_size,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": self._hits / total if total > 0 else 0.0,
            }

    def _evict_expired_locked(self) -> int:
        now: float = time.monotonic()
        expired: list[Hashable] = [k for k, (_, e) in self._data.items() if e <= now]
        for k in expired:
            del self._data[k]
        return len(expired)

    def _evict_stale_expired_locked(self) -> int:
        if not self._stale_data:
            return 0
        now: float = time.monotonic()
        expired: list[Hashable] = [k for k, (_, e) in self._stale_data.items() if e <= now]
        for k in expired:
            del self._stale_data[k]
        return len(expired)
