"""Is this server able to work? `/api/ready` answers for watchers, and the alerts and the settings check read the same disk limit.

`/api/health` stays apart on purpose: Fly restarts the machine when it fails, and a restart cures neither a full disk
nor a long write.
"""

import asyncio
import shutil
import sqlite3
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from . import monitor
from .store import Store

MIN_FREE_MB = 100
ANSWER_WITHIN = 1.8  # Seconds, so the whole answer takes less than two.
CACHE_SECONDS = 5.0  # The address is open to anyone, so asking often must cost nothing.
PROBE = "readiness"  # The usage row that is written and rolled back.


def free_mb(folder: Path) -> int:
    return shutil.disk_usage(folder).free // (1024 * 1024)


def database_works(store: Store) -> bool:
    """A read, and a write that is rolled back. It holds the write lock only for that one row."""
    try:
        with store.connect(write=True) as connection:
            store.usage(connection, PROBE, PROBE)
            store.add_usage(connection, PROBE, PROBE)
            connection.rollback()
    except sqlite3.Error:
        return False
    return True


class Readiness:
    """One check at a time in a thread of its own, however many people ask. Everything else runs on the event loop."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.beaten_at = time.monotonic()
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="ready")
        self._running: Future[None] | None = None
        self._started = 0.0
        self._finished = float("-inf")
        self._found = {"database": False, "disk": False}

    def beat(self) -> None:
        """The server's loop calls this each time round."""
        self.beaten_at = time.monotonic()

    def close(self) -> None:
        self._thread.shutdown(wait=False, cancel_futures=True)

    def _look(self, found: dict[str, bool]) -> None:
        try:
            found["disk"] = free_mb(self.store.path.parent) >= MIN_FREE_MB
        except OSError:
            pass
        found["database"] = database_works(self.store)  # Last: it can wait for someone else's write.
        self._finished = time.monotonic()

    async def check(self) -> dict[str, str]:
        time_now = time.monotonic()
        if (self._running is None or self._running.done()) and time_now - self._finished >= CACHE_SECONDS:
            self._found = {"database": False, "disk": False}
            self._started = time_now
            self._running = self._thread.submit(self._look, self._found)
        if self._running and not self._running.done():  # A check that hangs is not repeated, and later callers do not wait for it again.
            await asyncio.wait([asyncio.wrap_future(self._running)], timeout=max(0.0, self._started + ANSWER_WITHIN - time_now))
        working = {**self._found, "scheduler": time.monotonic() - self.beaten_at <= max(300, 5 * monitor.tick_seconds())}
        words = {name: "ok" if good else "failing" for name, good in working.items()}
        return {"status": "ok" if all(working.values()) else "failing", **words}
