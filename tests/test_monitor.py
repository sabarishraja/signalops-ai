"""Scheduled monitoring: watches, the change diff, alerts and the scheduler."""

from datetime import UTC, datetime, timedelta

from signalops import monitor
from signalops.models import Account, Evidence, Signal


def account_with(signals: dict[str, list[str]], **extra) -> Account:
    stamp = "2026-12-01T00:00:00+00:00"
    account = Account(
        id="acc", campaign_id="camp", name="Northwind", domain="northwind.example", industry="", description="",
        mode="live", created_at=stamp, updated_at=stamp, geography="", size="", discovery_reason="", origin="", urls=[],
        **extra,
    )
    ids = sorted({item for values in signals.values() for item in values})
    account.evidence = [
        Evidence(id=item, title=f"Source {item}", url=f"https://northwind.example/{item}", excerpt="x",
                 retrieved_at=stamp, source_type="Public webpage", origin="Test")
        for item in ids
    ]
    account.signals = [
        Signal(id=key, category=key.title(), evidence_ids=values, explanation="e", relevance="r", recency="1 days ago",
               confidence="Medium", implication="i")
        for key, values in signals.items()
    ]
    return account


def test_first_check_sets_a_baseline_without_alerts():
    account = account_with({"funding": ["e1"]})
    assert monitor.diff(account) == []
    assert account.baseline_at
    assert account.signal_history == {"funding": ["e1"]}


def test_new_signal_and_new_source_raise_alerts():
    account = account_with({"funding": ["e1"]})
    monitor.diff(account)
    later = account_with({"funding": ["e1", "e2"], "leadership": ["e3"]},
                         signal_history=account.signal_history, baseline_at=account.baseline_at)
    alerts = {(item.signal_id, item.kind, tuple(item.evidence_ids)) for item in monitor.diff(later)}
    assert alerts == {("funding", "new_source", ("e2",)), ("leadership", "new_signal", ("e3",))}
    assert later.signal_history == {"funding": ["e1", "e2"], "leadership": ["e3"]}
    again = account_with({"funding": ["e1", "e2"], "leadership": ["e3"]},
                         signal_history=later.signal_history, baseline_at=later.baseline_at)
    assert monitor.diff(again) == []


def test_a_signal_that_disappears_and_returns_with_known_sources_is_quiet():
    account = account_with({"funding": ["e1"]})
    monitor.diff(account)
    gone = account_with({}, signal_history=account.signal_history, baseline_at=account.baseline_at)
    assert monitor.diff(gone) == []
    back = account_with({"funding": ["e1"]}, signal_history=gone.signal_history, baseline_at=gone.baseline_at)
    assert monitor.diff(back) == []


def test_watched_demo_campaign_alerts_on_followup_sources(client):
    campaign = client.post("/api/campaigns", json={"name": "Watch me", "mode": "demo", "account_limit": 6}).json()
    watch = client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 24})
    assert watch.status_code == 200, watch.text
    assert watch.json()["interval_hours"] == 24
    workflow = client.app.state.workflow

    first = workflow.enqueue(campaign["id"])
    workflow.execute(first.id)
    assert client.get("/api/alerts", params={"campaign_id": campaign["id"]}).json() == []

    second = workflow.enqueue(campaign["id"])
    workflow.execute(second.id)
    alerts = client.get("/api/alerts", params={"campaign_id": campaign["id"]}).json()
    kinds = {(item["account_name"], item["kind"], item["category"]) for item in alerts}
    assert ("Harbor Ledger", "new_signal", "Compliance program") in kinds
    assert ("Aster Relay", "new_source", "AI product launch") in kinds
    assert all(item["run_id"] == second.id and not item["read"] for item in alerts)
    account = client.get(f"/api/accounts/{alerts[0]['account_id']}").json()
    assert set(alerts[0]["evidence_ids"]) <= {item["id"] for item in account["evidence"]}

    # A third run with nothing new is quiet, and reading clears the unread count.
    third = workflow.enqueue(campaign["id"])
    workflow.execute(third.id)
    assert len(client.get("/api/alerts", params={"campaign_id": campaign["id"]}).json()) == len(alerts)
    assert client.post("/api/alerts/read", json={"campaign_id": campaign["id"]}).json() == {"updated": len(alerts)}
    assert client.get("/api/alerts", params={"unread": True}).json() == []


def test_scheduler_runs_due_watches_and_moves_them_forward(client):
    workflow = client.app.state.workflow
    campaign = client.post("/api/campaigns", json={"name": "Due", "mode": "demo", "account_limit": 2}).json()
    client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 168})
    start = datetime.now(UTC)
    assert monitor.tick(workflow, start) == []  # Not due for a week.

    later = start + timedelta(days=8)
    started = monitor.tick(workflow, later)
    assert len(started) == 1
    watch = workflow.store.watch(campaign["id"])
    assert watch.next_at > later.isoformat()
    assert watch.last_checked_at == later.isoformat(timespec="milliseconds")
    assert monitor.tick(workflow, later) == []  # Already moved forward.
    workflow.execute(started[0])
    assert workflow.store.run(started[0]).status == "completed"


def test_scheduler_waits_when_the_site_is_busy(client):
    workflow = client.app.state.workflow
    campaign = client.post("/api/campaigns", json={"name": "Busy", "mode": "demo", "account_limit": 2}).json()
    other = client.post("/api/campaigns", json={"name": "Other", "mode": "demo", "account_limit": 2}).json()
    client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 24})
    blocking = workflow.enqueue(other["id"])  # Local mode allows one run at a time.
    later = datetime.now(UTC) + timedelta(days=2)
    assert monitor.tick(workflow, later) == []
    assert workflow.store.watch(campaign["id"]).next_at <= later.isoformat()  # Still due: retried next tick.
    workflow.execute(blocking.id)
    assert len(monitor.tick(workflow, later)) == 1


def test_unwatch_and_validation(client):
    campaign = client.post("/api/campaigns", json={"name": "W", "mode": "demo", "account_limit": 2}).json()
    assert client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 5}).status_code == 422
    assert client.put("/api/campaigns/missing/watch", json={"interval_hours": 24}).status_code == 404
    client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 24})
    assert [item["campaign_id"] for item in client.get("/api/watches").json()] == [campaign["id"]]
    assert client.delete(f"/api/campaigns/{campaign['id']}/watch").status_code == 204
    assert client.get("/api/watches").json() == []


def test_public_mode_watches_only_own_demo_campaigns(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "public.sqlite3"))
    monkeypatch.setenv("SIGNALOPS_PUBLIC", "1")
    monkeypatch.setenv("SIGNALOPS_HASH_SALT", "salt")
    monkeypatch.setenv("SIGNALOPS_TRUST_PROXY", "1")
    from signalops.main import app

    mine, theirs = {"X-Forwarded-For": "203.0.113.7"}, {"X-Forwarded-For": "198.51.100.9"}
    with TestClient(app) as http:
        sample = next(item for item in http.get("/api/campaigns").json() if item["is_sample"])
        assert http.put(f"/api/campaigns/{sample['id']}/watch", json={"interval_hours": 24}, headers=mine).status_code == 403
        live = http.post("/api/campaigns", headers=mine, json={
            "name": "Live", "mode": "live", "urls": ["https://example.com/news"], "account_limit": 1,
        }).json()
        assert http.put(f"/api/campaigns/{live['id']}/watch", json={"interval_hours": 24}, headers=mine).status_code == 403
        demo = http.post("/api/campaigns", headers=mine, json={"name": "Demo", "mode": "demo", "account_limit": 2}).json()
        assert http.put(f"/api/campaigns/{demo['id']}/watch", json={"interval_hours": 24}, headers=theirs).status_code == 403
        assert http.put(f"/api/campaigns/{demo['id']}/watch", json={"interval_hours": 24}, headers=mine).status_code == 200
        assert http.post("/api/alerts/read", json={"campaign_id": demo["id"]}, headers=theirs).status_code == 403
        assert http.post("/api/alerts/read", json={}, headers=mine).status_code == 422  # Must name a campaign.


def test_alert_event_for_the_webhook():
    from signalops.models import Alert
    from signalops.notify import alerts_event, slack_text

    alert = Alert(id="a", campaign_id="c", run_id="r", account_id="acc", account_name="Northwind",
                  account_domain="northwind.example", signal_id="s", category="Funding round", kind="new_signal",
                  evidence_ids=["e1"], explanation="The source states a Series B.", created_at="2026-12-20T00:00:00+00:00")
    account = account_with({"funding": ["e1"]})
    event = alerts_event("Watch me", [alert], {"acc": account})
    assert event["event"] == "signals.new"
    assert event["alerts"][0]["sources"][0]["url"] == "https://northwind.example/e1"
    text = slack_text(event)
    assert "New signal" in text and "Northwind" in text and "Funding round" in text
