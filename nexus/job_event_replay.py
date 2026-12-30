"""Bounded replay for a single background job run."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

MAX_EVENTS = 256
MAX_BYTES = 4 * 1024 * 1024
MAX_FINISHED_RUNS = 16
RETENTION_SECONDS = 300
PING_SECONDS = 15


class ReplayGapError(Exception):
    pass


class JobEventRun:
    def __init__(self, owner: str) -> None:
        self.owner = owner
        self.run_id = uuid4().hex
        self.last = 0
        self.finished_at: float | None = None
        self._events: deque[tuple[int, bytes]] = deque()
        self._bytes = 0
        self._changed = asyncio.Event()

    def append(self, event: dict[str, object]) -> None:
        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()
        self.last += 1
        self._events.append((self.last, payload))
        self._bytes += len(payload)
        while len(self._events) > MAX_EVENTS or self._bytes > MAX_BYTES:
            self._bytes -= len(self._events.popleft()[1])
        self._notify()

    def finish(self) -> None:
        self.finished_at = monotonic()
        self._notify()

    def _notify(self) -> None:
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    def open(self, cursor: str | None) -> JobEventSubscription | None:
        after = 0
        if cursor is not None:
            run, _, raw = cursor.partition(":")
            if run != self.run_id or not raw.isascii() or not raw.isdecimal() or len(raw) > 20:
                return None
            after = int(raw)
        if self._has_gap(after) or after > self.last:
            return None
        return JobEventSubscription(self, after)

    @property
    def initial_cursor(self) -> str:
        return f"{self.run_id}:0"

    def _has_gap(self, after: int) -> bool:
        first = self._events[0][0] if self._events else self.last + 1
        return after + 1 < first

    async def events(self, after: int) -> AsyncIterator[tuple[str | None, dict[str, object]]]:
        while True:
            if self._has_gap(after):
                raise ReplayGapError
            if after < self.last:
                after, data = self._events[after + 1 - self._events[0][0]]
                yield f"{self.run_id}:{after}", json.loads(data)
            elif self.finished_at is not None:
                return
            else:
                try:
                    await asyncio.wait_for(self._changed.wait(), timeout=PING_SECONDS)
                except TimeoutError:
                    yield None, {"type": "ping"}


@dataclass(frozen=True, slots=True)
class JobEventSubscription:
    run: JobEventRun
    after: int

    def events(self) -> AsyncIterator[tuple[str | None, dict[str, object]]]:
        return self.run.events(self.after)


class JobEventReplay:
    def __init__(self) -> None:
        self.runs: dict[int, JobEventRun] = {}

    def prune(self) -> None:
        now = monotonic()
        finished = [(run.finished_at, job_id) for job_id, run in self.runs.items() if run.finished_at is not None]
        for _, job_id in sorted(finished)[:max(0, len(finished) - MAX_FINISHED_RUNS)]:
            self.runs.pop(job_id)
        for at, job_id in finished:
            if now - at >= RETENTION_SECONDS:
                self.runs.pop(job_id, None)
