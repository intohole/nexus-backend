"""键控互斥注册表原语：按业务键（用户/项目/订单/集合）串行化并发操作。

r340 收归七仓同构手搓（verseCraft/WisePath/lyra/geniusStudent/adSmart/
piying×2/goldenFish）：模块级 dict[int, asyncio.Lock] 的三种分叉形态——
guard 锁缺失（check-then-set 竞态）、键永不驱逐（长进程无界增长债）、
摆放层级漂移。本原语统一 guard 正确创建 + slot() 引用计数安全驱逐。
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import AsyncIterator, Hashable, Optional

__all__ = ["KeyedLocks"]


class KeyedLocks:
    """键控锁注册表。

    - lock_for(key)：裸取锁（guard 保护创建）；持有期较长的场景用。
      max_keys 模式下裸取用法不受驱逐保护，见 slot()。
    - slot(key)：异步上下文管理器，进入即持锁，退出按 max_keys 安全驱逐——
      引用计数覆盖「等待锁+持锁」全程，绝不驱逐有人在等的锁；
      仅未持有且零引用的最旧键可被驱逐。有界模式请一律走 slot()。
    """

    def __init__(self, max_keys: Optional[int] = None) -> None:
        self._locks: OrderedDict[Hashable, asyncio.Lock] = OrderedDict()
        self._refs: dict[Hashable, int] = {}
        self._guard = asyncio.Lock()
        self._max_keys = max_keys

    async def lock_for(self, key: Hashable) -> asyncio.Lock:
        async with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[key] = lock
            else:
                self._locks.move_to_end(key)
            return lock

    @asynccontextmanager
    async def slot(self, key: Hashable) -> AsyncIterator[None]:
        lock = await self.lock_for(key)
        self._refs[key] = self._refs.get(key, 0) + 1
        try:
            async with lock:
                yield
        finally:
            remaining = self._refs.get(key, 1) - 1
            if remaining > 0:
                self._refs[key] = remaining
            else:
                self._refs.pop(key, None)
            await self._evict()

    async def _evict(self) -> None:
        if self._max_keys is None:
            return
        async with self._guard:
            while len(self._locks) > self._max_keys:
                for key, lock in list(self._locks.items()):
                    if key not in self._refs and not lock.locked():
                        del self._locks[key]
                        break
                else:
                    return
