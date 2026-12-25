"""Scheduled monitoring: rerun watched campaigns and report what changed since the last check.

`diff` is pure and runs inside the Buying Signal Detection stage. `tick` finds due watches and queues their runs; the
server's background loop calls it every minute and executes what it queued.
"""

import logging
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from .models import Account, Alert, AlertKind, Scout, Watch, now
from .store import identifier

if TYPE_CHECKING:  # The workflow imports this module for diff().
    from .workflow import Workflow

LOG = logging.getLogger("signalops.monitor")
STALE_DAYS = 60  # A page published longer ago than this is old news, even if search only found it now.


def tick_seconds() -> int:
    try:
        return max(5, int(os.getenv("SIGNALOPS_MONITOR_TICK", "60")))
    except ValueError:
        return 60


def diff(account: Account, run_id: str = "", at: str | None = None, scouts: Sequence[Scout] = ()) -> list[Alert]:
    """Alerts for signals or sources this account did not have before, and the updated memory on the account.

    The first check only records a baseline: everything would be "new", which says nothing. The first
    check with a new scout, or a changed one, is a baseline for that scout.
    """
    stamp = at or now()
    alerts: list[Alert] = []
    history = account.signal_history
    first = {item.id for item in scouts if f"{item.id}:{item.version}" not in history}
    if account.baseline_at:
        published = {item.id: item.published_at for item in account.evidence}
        # Demo sources are dated against a fixed demo day, so only live research applies the staleness rule.
        cutoff = None if account.mode == "demo" else (
            datetime.fromisoformat(stamp) - timedelta(days=STALE_DAYS)).date().isoformat()
        for signal in account.signals:
            if signal.agent_id in first:
                continue
            seen = history.get(signal.id)
            fresh = [
                item for item in signal.evidence_ids
                if (seen is None or item not in seen)
                and not (cutoff and published.get(item) and (published[item] or "")[:10] < cutoff)
            ]
            if not fresh:
                continue
            kind: AlertKind = "new_signal" if seen is None else "new_source"
            alerts.append(Alert(
                id=identifier(run_id, account.id, signal.id, kind), campaign_id=account.campaign_id, run_id=run_id,
                account_id=account.id, account_name=account.name, account_domain=account.domain,
                signal_id=signal.id, category=signal.category, kind=kind, evidence_ids=fresh,
                explanation=signal.explanation, created_at=stamp,
            ))
    for signal in account.signals:
        history[signal.id] = list(dict.fromkeys([*history.get(signal.id, []), *signal.evidence_ids]))
    for scout in scouts:
        history.setdefault(f"{scout.id}:{scout.version}", [])
    account.baseline_at = account.baseline_at or stamp
    return alerts


def next_check(watch: Watch, moment: datetime) -> str:
    return (moment + timedelta(hours=watch.interval_hours)).isoformat(timespec="milliseconds")


def new_watch(campaign_id: str, interval_hours: int, moment: datetime | None = None) -> Watch:
    moment = moment or datetime.now(UTC)
    stamp = moment.isoformat(timespec="milliseconds")
    return Watch(campaign_id=campaign_id, interval_hours=interval_hours, created_at=stamp,  # type: ignore[arg-type]
                 next_at=(moment + timedelta(hours=interval_hours)).isoformat(timespec="milliseconds"))


def tick(workflow: "Workflow", moment: datetime | None = None) -> list[str]:
    """Queue a run for every due watch. Returns the queued run ids; the caller executes them."""
    from .workflow import BudgetReached, ServiceFull, SiteBusy, WorkflowConflict

    moment = moment or datetime.now(UTC)
    stamp = moment.isoformat(timespec="milliseconds")
    started: list[str] = []
    for listed in workflow.store.watches():
        try:
            run_id = _check(workflow, listed.campaign_id, moment, stamp, SiteBusy, WorkflowConflict, BudgetReached, ServiceFull)
        except Exception as exc:  # One broken watch must not strand the runs this tick already queued.
            LOG.warning("Watched campaign check failed (%s).", type(exc).__name__)
            continue
        if run_id:
            started.append(run_id)
    return started


def _check(workflow: "Workflow", campaign_id: str, moment: datetime, stamp: str,
           busy: type[Exception], conflict: type[Exception], spent: type[Exception], full: type[Exception]) -> str | None:
    watch = workflow.store.watch(campaign_id)  # Fresh: the person may have stopped watching meanwhile.
    if watch is None or watch.next_at > stamp:
        return None
    try:
        run = workflow.enqueue(campaign_id)
    except busy:
        return None  # Still due: the next tick tries again.
    except full:  # The whole server is done for the day, which is not this workspace's doing.
        watch.next_at = (moment + timedelta(hours=1)).isoformat(timespec="milliseconds")
        workflow.store.update_watch(watch)
        return None
    except spent:  # Wait for the next interval rather than trying every minute, and say so on the page.
        watch.next_at = next_check(watch, moment)
        watch.skipped_at = stamp
        workflow.store.update_watch(watch)
        return None
    except (conflict, KeyError):
        # Already running (this check is covered) or the campaign is gone: move to the next interval.
        watch.next_at = next_check(watch, moment)
        workflow.store.update_watch(watch)
        return None
    watch.next_at = next_check(watch, moment)
    watch.last_checked_at = stamp
    watch.last_run_id = run.id
    watch.skipped_at = None
    workflow.store.update_watch(watch)
    return run.id
