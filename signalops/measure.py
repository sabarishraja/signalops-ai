"""How the service is doing, in counts: how long pages, runs and database writes take, and what went wrong.

Counted in memory and added to the database by the server's loop, so measuring costs a request nothing. Durations go into
fixed buckets, which is enough to say "95% within one second" and holds nothing about who asked for what. The enterprise
plan names the numbers at which the architecture has to change; these are those numbers.
"""

import threading
from bisect import bisect_left
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from .models import Measure

if TYPE_CHECKING:
    from .store import Store

# The upper edge of each bucket, in milliseconds. What takes longer than the last goes into one more.
EDGES = (50, 100, 250, 500, 1_000, 2_500, 5_000, 10_000, 30_000, 60_000, 300_000, 900_000, 1_800_000, 3_600_000)
TIMED = ("page", "page_busy", "write_wait", "queue_wait", "run")
COUNTED = ("error", "cut")
DAYS = 7
KEEP_DAYS = 400
_lock = threading.Lock()
_waiting: Counter[tuple[str, int]] = Counter()


def observe(name: str, ms: float) -> None:
    with _lock:
        _waiting[name, bisect_left(EDGES, ms)] += 1


def count(name: str) -> None:
    with _lock:
        _waiting[name, 0] += 1


def waiting() -> dict[str, int]:
    """What was counted since the last save."""
    found: Counter[str] = Counter()
    with _lock:
        for (name, _), number in _waiting.items():
            found[name] += number
    return dict(found)


def reset() -> None:
    with _lock:
        _waiting.clear()


def flush(store: "Store", time: datetime | None = None) -> None:
    """Add what was counted to today's rows. If that fails, it is kept for the next time."""
    time = time or datetime.now(UTC)
    with _lock:
        taken = dict(_waiting)
        _waiting.clear()
    try:
        store.add_measures(f"{time:%Y-%m-%d}", taken, f"{time - timedelta(days=KEEP_DAYS):%Y-%m-%d}")
    except BaseException:
        with _lock:
            _waiting.update(taken)
        raise


def _most_within(buckets: dict[int, int], total: int) -> int | None:
    """The time that at least 95% stayed within. None when that is beyond the last edge."""
    seen = 0
    for bucket, edge in enumerate(EDGES):
        seen += buckets.get(bucket, 0)
        if seen * 100 >= total * 95:
            return edge
    return None


def report(store: "Store", time: datetime | None = None) -> list[Measure]:
    """The last seven days, today included, with what is not saved yet."""
    time = time or datetime.now(UTC)
    found = store.measures(f"{time - timedelta(days=DAYS - 1):%Y-%m-%d}")
    with _lock:
        for (name, bucket), number in _waiting.items():
            buckets = found.setdefault(name, {})
            buckets[bucket] = buckets.get(bucket, 0) + number
    result = []
    for name in (*TIMED, *COUNTED):
        buckets = found.get(name, {})
        total = sum(buckets.values())
        result.append(Measure(name=name, count=total, most_within_ms=_most_within(buckets, total) if name in TIMED and total else None))
    return result
