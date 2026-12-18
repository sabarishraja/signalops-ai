import sqlite3

import pytest

from signalops.models import CampaignInput
from signalops.providers import LiveResearch
from signalops.sellers import load_sellers
from signalops.store import Store
from signalops.workflow import SiteBusy, Workflow, WorkflowConflict


def workflow(tmp_path, cap):
    store = Store(tmp_path / "db.sqlite3")
    store.initialize()
    return Workflow(store, load_sellers(), LiveResearch(None), None, max_concurrent=cap)


def campaign(flow, name):
    return flow.store.create_campaign(CampaignInput(name=name)).id


def test_two_campaigns_can_run_under_the_cap(tmp_path):
    flow = workflow(tmp_path, 2)
    first, second = campaign(flow, "One"), campaign(flow, "Two")
    flow.enqueue(first)
    flow.enqueue(second)
    with pytest.raises(WorkflowConflict) as raised:
        flow.enqueue(first)
    assert not isinstance(raised.value, SiteBusy)


def test_cap_reached_raises_site_busy(tmp_path):
    flow = workflow(tmp_path, 1)
    flow.enqueue(campaign(flow, "One"))
    with pytest.raises(SiteBusy):
        flow.enqueue(campaign(flow, "Two"))


def test_old_active_run_index_is_replaced(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE runs (id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL, started_at TEXT NOT NULL, "
            "status TEXT NOT NULL, payload TEXT NOT NULL)"
        )
        connection.execute("CREATE UNIQUE INDEX active_run ON runs((1)) WHERE status IN ('running', 'queued')")
    Store(path).initialize()
    with sqlite3.connect(path) as connection:
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "active_run_per_campaign" in names
    assert "active_run" not in names
