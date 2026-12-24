"""A cache whose readers never wait: stale values are refreshed in the background."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

log = logging.getLogger(__name__)

RETRY_SECONDS = 60.0
FORGET_SECONDS = 86400.0


@dataclass
class _Entry:
    value: Any = None
    fetched_at: float | None = None
    due_at: float = float("-inf")
    used_at: float = 0.0
    failing: bool = False
    task: asyncio.Task | None = None


class BackgroundCache:
    def __init__(self, monotonic: Callable[[], float], parallel: int = 2) -> None:
        self._mono = monotonic
        self._entries: dict[tuple, _Entry] = {}
        self._slots = asyncio.Semaphore(parallel)

    def get(
        self, key: tuple, ttl: float, fetch: Callable[[], Awaitable[Any]], keep: float | None = None
    ) -> Any:
        """The last value (None if there isn't one yet), refreshing it if it is
        older than `ttl`. After `keep` seconds without a refresh it is dropped."""
        entry = self._touch(key, ttl, fetch)
        if entry.fetched_at is None:
            return None
        if keep is not None and self._mono() - entry.fetched_at > keep:
            return None
        return entry.value

    async def wait(self, key: tuple, ttl: float, fetch: Callable[[], Awaitable[Any]]) -> Any:
        """Like get(), but waits for a refresh that is needed."""
        entry = self._touch(key, ttl, fetch)
        if entry.task:
            await asyncio.wait([entry.task])
        return entry.value

    def _touch(self, key: tuple, ttl: float, fetch: Callable[[], Awaitable[Any]]) -> _Entry:
        now = self._mono()
        entry = self._entries.get(key)
        if entry is None:
            self._entries = {
                k: e for k, e in self._entries.items() if e.task or now - e.used_at < FORGET_SECONDS
            }
            entry = self._entries[key] = _Entry()
        entry.used_at = now
        if entry.task is None and now >= entry.due_at:
            entry.task = asyncio.create_task(self._refresh(key, entry, ttl, fetch))
        return entry

    async def _refresh(self, key: tuple, entry: _Entry, ttl: float, fetch) -> None:
        try:
            async with self._slots:
                entry.value = await fetch()
            entry.fetched_at = self._mono()
            entry.due_at = entry.fetched_at + ttl
            entry.failing = False
        except Exception as exc:
            entry.due_at = self._mono() + RETRY_SECONDS
            if not entry.failing:  # once, not every minute of an outage
                # Not the message: some URLs contain the home location.
                log.warning("could not load %s: %s", key[0], exc.__class__.__name__)
            entry.failing = True
        finally:
            entry.task = None

    async def settle(self) -> None:
        """Wait for the refreshes that are running."""
        while tasks := [e.task for e in self._entries.values() if e.task]:
            await asyncio.wait(tasks)

    async def close(self) -> None:
        tasks = [e.task for e in self._entries.values() if e.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
