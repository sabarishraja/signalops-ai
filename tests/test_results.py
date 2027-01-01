"""What happened to approved messages: recording it, who may, and how it is counted."""

import sqlite3
from contextlib import closing

import pytest

from signalops import store as module
from signalops.models import Account, CampaignInput, Draft, Outcome, QualityReview, Run
from signalops.store import SCHEMA_VERSION, Store
from tests.people import OWNER, join, sign_in
from tests.test_api import campaign_run, checked, detail
from tests.test_review import approvable, approve

AT = "2027-01-01T09:00:00.000+00:00"
NOTHING = {"approved": 0, "sent": 0, "replied": 0, "meetings": 0, "declined": 0, "by_signal": [], "by_channel": [], "simulated": False}


def url(draft):
    return f"/api/drafts/{draft['id']}/outcome"


def put(client, draft, kind="sent", **options):
    return client.put(url(draft), json={"kind": kind, "version": draft["version"]}, **options)


def results(client, **params):
    return checked(client.get("/api/results", params=params))


def events(client):
    return [(item["action"], item["summary"]) for item in client.get("/api/audit").json() if "outcome" in item["action"]]


def stored(client, account_id):
    return checked(client.get(f"/api/accounts/{account_id}/outcomes"))


def draft_of(client, account_id, channel="email"):
    return next(item for item in detail(client, account_id)["drafts"] if item["channel"] == channel)


@pytest.fixture
def approved(client):
    """An account whose email, follow-up and LinkedIn message are approved, and its email."""
    account = approvable(client, campaign_run(client))
    approve(client, account["id"], "email", "follow_up", "linkedin")
    return account, draft_of(client, account["id"])


# ---- Recording --------------------------------------------------------------------------------

@pytest.mark.parametrize(("kind", "replied", "meetings", "declined"), [("sent", 0, 0, 0), ("replied", 1, 0, 0), ("meeting", 1, 1, 0), ("declined", 1, 0, 1)])
def test_every_kind_is_recorded_and_counted(client, approved, kind, replied, meetings, declined):
    account, draft = approved
    saved = checked(put(client, draft, kind))
    assert {key: saved[key] for key in ("draft_id", "account_id", "version", "channel", "signal", "kind")} == {
        "draft_id": draft["id"], "account_id": account["id"], "version": draft["version"], "channel": "email", "signal": account["strongest_signal"], "kind": kind}
    assert stored(client, account["id"]) == [saved]
    row = {"sent": 1, "replied": replied, "meetings": meetings, "declined": declined}
    assert results(client) == {"approved": 3, **row, "by_signal": [{"name": account["strongest_signal"], **row}], "by_channel": [{"name": "email", **row}], "simulated": True}


def test_it_can_be_changed_and_cleared_with_one_event_each(client, approved):
    account, draft = approved
    first = checked(put(client, draft))
    assert checked(put(client, draft)) == first  # The same again changes nothing, not even the time.
    checked(put(client, draft, "meeting"))
    assert client.delete(url(draft)).status_code == client.delete(url(draft)).status_code == 204
    assert stored(client, account["id"]) == [] and results(client)["sent"] == 0
    label = f"Email to {account['name']}"
    assert events(client) == [("draft.outcome_cleared", f"{label}: Meeting booked"), ("draft.outcome_recorded", f"{label}: Meeting booked"),
                              ("draft.outcome_recorded", f"{label}: Sent, no answer yet")]


@pytest.mark.parametrize("channel", ["objections", "handoff"])
def test_what_is_never_sent_has_no_outcome(client, approved, channel):
    account, _ = approved
    draft = draft_of(client, account["id"], channel)
    client.post(f"/api/drafts/{draft['id']}/approve", params={"accept_unsourced": True})
    assert put(client, draft).status_code == 409 and "never sent" in put(client, draft).json()["detail"]
    assert results(client)["approved"] == 3  # Nor is it among the approved messages.


def test_a_draft_that_is_not_approved_is_refused(client):
    account = approvable(client, campaign_run(client))
    answer = put(client, account["drafts"][0])
    assert answer.status_code == 409 and "Approve" in answer.json()["detail"]
    assert events(client) == []


@pytest.mark.parametrize("body", [{"kind": "won"}, {"kind": None}, {}, {"kind": "replied", "note": "Jo said yes"}])
def test_only_the_four_words_are_taken(client, approved, body):
    assert client.put(url(approved[1]), json=body).status_code == 422


def test_a_first_record_waits_for_the_run_to_end(client, approved):
    """Research empties the strongest signal until its last stage, and the record would keep the empty one for good."""
    from signalops.main import app

    account, draft = approved
    store, run = app.state.workflow.store, Run(id="r-now", campaign_id=account["campaign_id"], status="running", started_at=AT)
    with store.connect(write=True) as connection:
        store.write_run(connection, run)
    refused = put(client, draft)
    assert refused.status_code == 409 and "run to finish" in refused.json()["detail"]
    with store.connect(write=True) as connection:
        store.write_run(connection, run.model_copy(update={"status": "completed"}))
    assert checked(put(client, draft))["signal"] == account["strongest_signal"]
    with store.connect(write=True) as connection:
        store.write_run(connection, run.model_copy(update={"id": "r-next"}))
    assert checked(put(client, draft, "replied"))["signal"] == account["strongest_signal"]  # Its signal is known, so an answer need not wait.


def test_a_page_left_open_cannot_record_a_version_it_never_showed(client, approved):
    account, draft = approved
    assert client.patch(f"/api/drafts/{draft['id']}", json={"body": draft["body"] + "\n\nOpen to a call?"}).status_code == 200
    approve(client, account["id"], "email")
    refused = put(client, draft)
    assert refused.status_code == 409 and "changed" in refused.json()["detail"]
    assert stored(client, account["id"]) == []
    assert checked(put(client, draft_of(client, account["id"])))["version"] > draft["version"]


def test_an_approval_taken_back_keeps_what_happened(client, approved):
    """The message had already gone out, and its answer can still arrive."""
    account, draft = approved
    checked(put(client, draft))
    checked(client.post(f"/api/drafts/{draft['id']}/unapprove"))
    assert results(client)["sent"] == 1 and results(client)["approved"] == 2
    assert checked(put(client, draft, "replied"))["kind"] == "replied"
    assert client.delete(url(draft)).status_code == 204
    assert put(client, draft).status_code == 409  # Now it would be a new record, of a draft nobody approved.


def test_it_outlives_research_that_rewrites_the_drafts(client, approved):
    account, draft = approved
    checked(put(client, draft))
    signal = next(item for item in account["signals"] if item["category"] == account["strongest_signal"])
    for _ in range(2):  # The sample's second check brings another source, so the signal goes only after the second mark.
        checked(client.put(f"/api/accounts/{account['id']}/signals/{signal['id']}/verdict", json={"verdict": "wrong"}))
        checked(client.post(f"/api/campaigns/{account['campaign_id']}/run"))
    after = detail(client, account["id"])
    new = draft_of(client, account["id"])
    assert (new["status"], new["version"]) == ("pending", draft["version"] + 2) and after["strongest_signal"] != account["strongest_signal"]
    late = checked(put(client, new, "meeting"))  # The answer to the message that was sent, not to the new draft.
    assert (late["version"], late["signal"]) == (draft["version"], account["strongest_signal"])
    assert [item["name"] for item in results(client)["by_signal"]] == [account["strongest_signal"]]


# ---- Who may ----------------------------------------------------------------------------------

def test_another_workspace_finds_nothing(client, approved):
    account, draft = approved
    checked(put(client, draft))
    headers = {"X-SignalOps-Workspace": checked(client.post("/api/workspaces", json={"name": "Other"}))["id"]}
    assert put(client, draft, "replied", headers=headers).status_code == client.delete(url(draft), headers=headers).status_code == 404
    assert client.get(f"/api/accounts/{account['id']}/outcomes", headers=headers).status_code == 404
    assert client.get("/api/results", params={"campaign_id": account["campaign_id"]}, headers=headers).status_code == 404
    assert client.get("/api/results", headers=headers).json() == NOTHING
    assert client.get("/api/results", params={"campaign_id": "missing"}).status_code == 404
    assert stored(client, account["id"])[0]["kind"] == "sent"


def test_a_viewer_reads_and_a_member_records(team):
    owner = sign_in(OWNER)
    account = approvable(owner, campaign_run(owner))
    approve(owner, account["id"], "email")
    draft = draft_of(owner, account["id"])
    viewer, member = join(owner, "vi@client.example", "viewer"), join(owner, "mo@agency.example")
    saved = checked(put(member, draft, "replied"))
    assert saved["actor"] == member.get("/api/session").json()["user"]["id"]
    assert put(viewer, draft).status_code == viewer.delete(url(draft)).status_code == 403
    assert results(viewer)["replied"] == 1 and stored(viewer, account["id"]) == [saved]
    found = checked(owner.get("/api/workspaces/default/download"))
    assert found["outcomes"] == [saved]


def test_the_shared_sample_refuses_and_a_visitors_own_copy_does_not(make_client):
    http, _ = make_client(public_mode=True)
    mine, theirs = {"X-Forwarded-For": "203.0.113.5"}, {"X-Forwarded-For": "203.0.113.9"}
    with http as client:
        sample = checked(client.get("/api/accounts", headers=mine))[0]
        draft = checked(client.get(f"/api/accounts/{sample['id']}", headers=mine))["drafts"][0]
        assert put(client, draft, headers=mine).status_code == client.delete(url(draft), headers=mine).status_code == 403
        campaign = checked(client.post("/api/campaigns", json={"name": "Mine", "mode": "demo"}, headers=mine))["id"]
        checked(client.post(f"/api/campaigns/{campaign}/run", headers=mine))
        ready = next(item for row in checked(client.get("/api/accounts", params={"campaign_id": campaign}, headers=mine))
                     for item in checked(client.get(f"/api/accounts/{row['id']}", headers=mine))["drafts"] if item["channel"] == "email" and item["review"]["status"] == "pass")
        checked(client.post(f"/api/drafts/{ready['id']}/approve", params={"accept_unsourced": True}, headers=mine))
        assert checked(put(client, ready, headers=mine))["actor"] is None
        assert put(client, ready, headers=theirs).status_code == 404
        assert checked(client.get("/api/results", headers=mine))["sent"] == 1
        assert checked(client.get("/api/results", headers=theirs))["sent"] == 0
        store = http.app.state.workflow.store
        with store.connect(write=True) as connection:  # The daily clean-up.
            store.delete_visitor_data(connection, "2100-01-01", "2100-01-01")
            assert connection.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0] == 0


# ---- Counting ---------------------------------------------------------------------------------

def made(store, mode="live", rows=(), status="approved", workspace="default"):
    """A campaign with one account and message for each (kind, signal, channel)."""
    campaign = store.create_campaign(CampaignInput(name=mode, mode=mode), workspace_id=workspace)
    with store.connect(write=True) as connection:
        for number, (kind, signal, channel) in enumerate(rows):
            name = f"{campaign.id}-{number}"
            store.write_account(connection, Account(
                id=name, campaign_id=campaign.id, name=name, domain=f"{number}.example", industry="", description="", mode=mode, geography="", size="",
                discovery_reason="", origin="", urls=[], created_at=AT, updated_at=AT))
            store.write_draft(connection, Draft(
                id=name, account_id=name, channel=channel, body="Hi", generated_body="Hi", status=status, evidence_ids=[], updated_at=AT,
                review=QualityReview(status="pass", score=100, issues=[], evidence_ids=[], suggestions=[])))
            if kind:
                store.write_outcome(connection, Outcome(draft_id=name, account_id=name, version=1, channel=channel, signal=signal, kind=kind, recorded_at=AT, actor=None))
    return campaign.id


@pytest.fixture
def store(client):
    from signalops.main import app

    return app.state.workflow.store


def test_rows_are_ordered_by_sent_then_name(client, store):
    made(store, rows=[("sent", "Hiring", "email"), ("replied", "funding", "linkedin"), ("meeting", "", "cold_call"), ("declined", "Launch", "email"), ("sent", "Launch", "email")])
    found = results(client)
    assert {key: found[key] for key in ("approved", "sent", "replied", "meetings", "declined", "simulated")} == {
        "approved": 5, "sent": 5, "replied": 3, "meetings": 1, "declined": 1, "simulated": False}
    assert [(item["name"], item["sent"], item["replied"]) for item in found["by_signal"]] == [("Launch", 2, 1), ("funding", 1, 1), ("Hiring", 1, 0), ("No dated signal", 1, 1)]
    assert [(item["name"], item["sent"]) for item in found["by_channel"]] == [("email", 3), ("cold_call", 1), ("linkedin", 1)]


def test_simulated_companies_leave_as_soon_as_a_live_campaign_is_in_view(client, store):
    demo = made(store, "demo", [("meeting", "Hiring", "email")] * 2)
    assert results(client)["simulated"] is True and results(client)["sent"] == 2
    live = made(store, "live")
    assert results(client) == NOTHING  # Nothing live was approved or recorded yet, and the practice numbers are gone.
    made(store, "live", [("replied", "Launch", "linkedin"), (None, "", "email")])
    found = results(client)
    assert (found["approved"], found["sent"], found["simulated"]) == (2, 1, False) and [item["name"] for item in found["by_signal"]] == ["Launch"]
    assert results(client, campaign_id=demo)["sent"] == 2 and results(client, campaign_id=demo)["simulated"] is True
    assert results(client, campaign_id=live) == NOTHING


# ---- Keeping and deleting -----------------------------------------------------------------------

def test_it_goes_with_its_campaign_and_its_workspace(client, store):
    def left():
        with store.connect() as connection:
            return connection.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0]

    other = checked(client.post("/api/workspaces", json={"name": "Other"}))["id"]
    gone = made(store, rows=[("sent", "", "email")])
    made(store, rows=[("sent", "", "email")], workspace=other)
    assert left() == 2
    with store.connect(write=True) as connection:
        connection.execute("DELETE FROM campaigns WHERE id=?", (gone,))
    assert left() == 1
    assert client.delete(f"/api/workspaces/{other}").status_code == 204
    assert left() == 0


def test_a_version_3_database_gains_the_table_and_the_release_before_can_go_back(tmp_path, monkeypatch):
    path = tmp_path / "live.sqlite3"

    def before():
        patch.setattr(module, "MIGRATIONS", module.MIGRATIONS[:3])
        patch.setattr(module, "SCHEMA_VERSION", 3)

    def tables():
        with closing(sqlite3.connect(path)) as connection:
            return {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}, connection.execute("PRAGMA user_version").fetchone()[0]

    with monkeypatch.context() as patch:
        before()
        Store(path).initialize()
        kept = Store(path).create_campaign(CampaignInput(name="Kept"))
        assert "outcomes" not in tables()[0] and tables()[1] == 3
    Store(path).initialize()
    assert "outcomes" in tables()[0] and tables()[1] == SCHEMA_VERSION >= 4
    made(Store(path), rows=[("sent", "", "email")])
    with monkeypatch.context() as patch:
        before()
        Store(path).initialize()  # A rollback opens it, and its deletions take the results along.
        assert kept.id in {item.id for item in Store(path).campaigns()}
        with Store(path).connect(write=True) as connection:
            connection.execute("DELETE FROM campaigns")
            assert connection.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0] == 0

