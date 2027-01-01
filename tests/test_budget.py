"""The monthly limit on live runs, for each workspace."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from signalops import monitor
from signalops.providers import LiveResearch
from signalops.workflow import BudgetReached
from tests.people import OWNER, join, sign_in

LIVE = {"name": "Live", "mode": "live", "urls": ["https://acme.example/"]}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], ["No network in tests."]))


def campaign(client, headers=None, **change):
    response = client.post("/api/campaigns", json=LIVE | change, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def run(client, campaign_id, headers=None):
    return client.post(f"/api/campaigns/{campaign_id}/run", headers=headers)


def limit(client, value, workspace="default"):
    return client.put(f"/api/workspaces/{workspace}/budget", json={"live_limit": value})


def budget(client, workspace="default"):
    found = next(item for item in client.get("/api/workspaces").json() if item["id"] == workspace)
    return found["live_used"], found["live_limit"]


def test_runs_are_counted_without_a_limit(client):
    assert budget(client) == (0, None)
    assert run(client, campaign(client)).status_code == 202
    assert budget(client) == (1, None)


def test_the_limit_stops_the_next_run(client):
    assert limit(client, 1).json()["live_limit"] == 1
    item = campaign(client)
    assert run(client, item).status_code == 202
    blocked = run(client, item)
    assert blocked.status_code == 429
    assert "this month's limit of 1 live run" in blocked.json()["detail"]
    assert budget(client) == (1, 1)
    assert len(client.get(f"/api/runs?campaign_id={item}").json()) == 1


def test_zero_pauses_and_empty_lifts(client):
    item = campaign(client)
    limit(client, 0)
    assert "paused" in run(client, item).json()["detail"]
    limit(client, None)
    assert run(client, item).status_code == 202


@pytest.mark.parametrize("value", [-1, 10_001, "many"])
def test_a_bad_limit_is_refused(client, value):
    assert limit(client, value).status_code == 422


def test_offline_runs_are_free(client):
    limit(client, 0)
    assert run(client, client.get("/api/campaigns").json()[0]["id"]).status_code == 202
    assert budget(client) == (0, 0)


def test_each_client_has_its_own(client):
    acme = client.post("/api/workspaces", json={"name": "Acme"}).json()["id"]
    there = {"X-SignalOps-Workspace": acme}
    limit(client, 0)
    assert run(client, campaign(client, there), there).status_code == 202
    assert (budget(client), budget(client, acme)) == ((0, 0), (1, None))


def test_a_failed_import_gives_the_run_back(client, monkeypatch):
    item = campaign(client)

    def fail(self, target):
        raise RuntimeError("search is down")

    monkeypatch.setattr(LiveResearch, "discover", fail)
    with pytest.raises(RuntimeError):
        client.post(f"/api/campaigns/{item}/import", json={"urls": ["https://beta.example/"]})
    assert budget(client) == (0, None)


def test_an_import_counts(client):
    limit(client, 0)
    assert client.post(f"/api/campaigns/{campaign(client)}/import", json={"urls": ["https://beta.example/"]}).status_code == 429


def test_a_new_month_starts_again(client, monkeypatch):
    from signalops import store

    limit(client, 1)
    item = campaign(client)
    run(client, item)
    monkeypatch.setattr(store, "month", lambda: "2999-01")  # Far off, so the real month never catches up with it.
    assert budget(client) == (0, 1)
    assert run(client, item).status_code == 202


def test_a_scheduled_check_respects_the_limit(client):
    from signalops.main import app

    workflow = app.state.workflow
    item = campaign(client)
    client.put(f"/api/campaigns/{item}/watch", json={"interval_hours": 24})
    limit(client, 0)
    later = datetime.now(UTC) + timedelta(days=2)
    assert monitor.tick(workflow, later) == []
    watch = next(entry for entry in client.get("/api/watches").json() if entry["campaign_id"] == item)
    assert watch["skipped_at"] and watch["last_checked_at"] is None
    assert watch["next_at"] > later.isoformat()  # Not retried every minute.
    limit(client, None)
    assert len(monitor.tick(workflow, later + timedelta(days=2))) == 1
    assert client.get("/api/watches").json()[0]["skipped_at"] is None


def test_two_runs_cannot_share_the_last_one(client):
    from signalops.main import app

    workflow = app.state.workflow
    workflow.max_concurrent = 8
    limit(client, 1)
    items = [campaign(client, name=f"Live {number}") for number in range(5)]

    def enqueue(item):
        try:
            workflow.enqueue(item)
            return "queued"
        except BudgetReached:
            return "refused"

    with ThreadPoolExecutor(5) as pool:
        assert sorted(pool.map(enqueue, items)) == ["queued"] + ["refused"] * 4


def test_only_an_owner_sets_it_and_it_is_recorded(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    assert limit(ana, 5).status_code == 403
    assert limit(owner, 5).status_code == 200
    event = owner.get("/api/audit").json()[0]
    assert (event["action"], event["summary"]) == ("workspace.budget_changed", "5 live runs a month")


def test_databases_from_before_budgets_are_upgraded(tmp_path):
    import sqlite3

    from signalops.store import Store

    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL)")
        connection.execute("INSERT INTO workspaces VALUES ('default', 'Agency', '2026-12-21')")
    store = Store(path)
    store.initialize()
    store.initialize()
    assert [(item.name, item.live_limit) for item in store.workspaces()] == [("Agency", None)]
