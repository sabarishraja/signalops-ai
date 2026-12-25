"""Data retention: delete campaigns nobody has used for as long as their workspace's owner chose.

`tick` runs in the monitor's loop. Each workspace has its own daily time, stored with it, so restarts neither skip nor
repeat a pass. `Store._last_used` says what counts as activity.
"""

import logging
import sqlite3
from datetime import datetime, timedelta

from .accounts import moment
from .models import RetentionPreview
from .store import Actor, Store

LOG = logging.getLogger("signalops.retention")
DAY = timedelta(days=1)  # Between passes, and before the first one, so a wrong choice can be taken back.
NAMES_SHOWN = 5


def preview(store: Store, workspace_id: str, keep_days: int, time: datetime | None = None) -> RetentionPreview:
    """What the first pass would delete if this were saved now. It counts campaigns that reach the limit by then."""
    first = (time or moment()) + DAY
    found = store.unused_campaigns(workspace_id, (first - timedelta(days=keep_days)).isoformat())
    return RetentionPreview(keep_days=keep_days, first_check=first.isoformat(), campaigns=len(found), accounts=sum(item[2] for item in found),
                            drafts=sum(item[3] for item in found), names=[item[1] for item in found[:NAMES_SHOWN]])


def save(store: Store, workspace_id: str, keep_days: int | None, actor: Actor, time: datetime | None = None) -> None:
    store.set_retention(workspace_id, keep_days, ((time or moment()) + DAY).isoformat(), actor)


def tick(store: Store, time: datetime | None = None) -> None:
    """Run every pass that is due. Trouble in one workspace never stops the others, and its pass stays due."""
    time = time or moment()
    try:
        due = store.due_retention(time.isoformat())
    except sqlite3.Error as exc:
        LOG.error("Data retention could not be read (%s).", type(exc).__name__)
        return
    for workspace_id, days in due:
        try:
            for campaign_id, *_ in store.unused_campaigns(workspace_id, (time - timedelta(days=days)).isoformat()):
                store.expire_campaign(workspace_id, campaign_id, time)
            store.finish_retention(workspace_id, time.isoformat(), (time + DAY).isoformat())
        except Exception as exc:
            LOG.error("A data retention pass failed (%s).", type(exc).__name__)
