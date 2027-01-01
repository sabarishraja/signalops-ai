"""How long a workspace keeps its campaigns. Times are passed in, never waited for."""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from signalops import retention
from signalops.models import CompanyChange, CrmSync
from signalops.store import Store
from tests.people import OWNER, join, register, sign_in
from tests.test_audit import log
from tests.test_teams import ws

DAY = timedelta(days=1)


@pytest.fixture
def owner(team):
    return sign_in(OWNER)


def store():
    from signalops.main import app

    return app.state.workflow.store


def at(days):
    return datetime.now(UTC) + days * DAY


def campaign(client, name="Old", headers=None, ran=True):
    created = client.post("/api/campaigns", json={"name": name, "mode": "demo", "account_limit": 2}, headers=headers).json()
    if ran:
        assert client.post(f"/api/campaigns/{created['id']}/run", headers=headers).status_code == 202
    return created


def keep(client, days, workspace="default"):
    return client.put(f"/api/workspaces/{workspace}/retention", json={"keep_days": days})


def names(client, headers=None):
    return {item["name"] for item in client.get("/api/campaigns", headers=headers).json() if not item["is_sample"]}


def age(campaign_id, days):
    """Move everything that happened to a campaign into the past."""
    stamp = at(-days).isoformat(timespec="milliseconds")
    with store().connect(write=True) as connection:
        connection.execute("UPDATE campaigns SET created_at=? WHERE id=?", (stamp, campaign_id))
        connection.execute("UPDATE runs SET started_at=?, payload=json_set(payload, '$.finished_at', ?) WHERE campaign_id=?", (stamp, stamp, campaign_id))
        connection.execute("UPDATE accounts SET payload=json_set(payload, '$.updated_at', ?) WHERE campaign_id=?", (stamp, campaign_id))
        connection.execute("UPDATE drafts SET payload=json_set(payload, '$.updated_at', ?) WHERE account_id IN (SELECT id FROM accounts WHERE campaign_id=?)", (stamp, campaign_id))
        connection.execute("UPDATE audit_events SET at=? WHERE target_id=?", (stamp, campaign_id))


def a_draft(client, created, headers=None):
    account = client.get("/api/accounts", params={"campaign_id": created["id"]}, headers=headers).json()[0]
    return client.get(f"/api/accounts/{account['id']}", headers=headers).json()["drafts"][0]


def test_everything_is_kept_by_default(owner):
    campaign(owner)
    retention.tick(store(), at(5000))
    assert names(owner) == {"Old"}
    assert owner.get("/api/workspaces").json()[0]["keep_days"] is None


def test_an_inactive_campaign_goes_with_everything_under_it(owner):
    old = campaign(owner)
    draft = a_draft(owner, old)
    owner.post(f"/api/drafts/{draft['id']}/feedback", json={"body": "Hm", "change": False})
    assert keep(owner, 30).json()["keep_days"] == 30
    retention.tick(store(), at(29))
    assert names(owner) == {"Old"}
    retention.tick(store(), at(31))
    assert names(owner) == set()
    with store().connect() as connection:
        left = {table: connection.execute(query, (old["id"],)).fetchone()[0] for table, query in {
            "accounts": "SELECT COUNT(*) FROM accounts WHERE campaign_id=?", "runs": "SELECT COUNT(*) FROM runs WHERE campaign_id=?",
        }.items()}
        orphans = connection.execute("SELECT (SELECT COUNT(*) FROM drafts WHERE account_id NOT IN (SELECT id FROM accounts)) + "
                                     "(SELECT COUNT(*) FROM steps WHERE run_id NOT IN (SELECT id FROM runs)) + (SELECT COUNT(*) FROM feedback)").fetchone()[0]
    assert left == {"accounts": 0, "runs": 0} and orphans == 0
    event = log(owner)[0]
    assert (event["action"], event["actor"], event["target_id"]) == ("campaign.expired", "SignalOps", old["id"])
    assert event["summary"] == "Old, with 2 accounts, 12 drafts and 1 run, after 30 days without activity"


def test_the_sample_is_never_deleted(owner):
    keep(owner, 30)
    retention.tick(store(), at(400))
    assert any(item["is_sample"] for item in owner.get("/api/campaigns").json())


def test_the_choices_are_fixed(owner):
    assert [keep(owner, days).status_code for days in (30, 90, 180, 365, None)] == [200] * 5
    assert [keep(owner, days).status_code for days in (0, 1, 31, -30)] == [422] * 4
    assert owner.put("/api/workspaces/default/retention", json={}).status_code == 422
    assert owner.get("/api/workspaces/default/retention?days=7").status_code == 422


def test_the_preview_says_what_would_go_and_changes_nothing(owner):
    old, recent = campaign(owner, "Old"), campaign(owner, "Recent")
    age(old["id"], 100)
    age(recent["id"], 40)
    shown = owner.get("/api/workspaces/default/retention?days=90").json()
    assert {key: shown[key] for key in ("campaigns", "accounts", "drafts", "names")} == {"campaigns": 1, "accounts": 2, "drafts": 12, "names": ["Old"]}
    assert datetime.fromisoformat(shown["first_check"]) > at(0.99)
    assert owner.get("/api/workspaces/default/retention?days=30").json()["campaigns"] == 2
    assert owner.get("/api/workspaces/default/retention?days=365").json()["campaigns"] == 0
    assert names(owner) == {"Old", "Recent"} and owner.get("/api/workspaces").json()[0]["keep_days"] is None


def test_the_preview_matches_what_the_first_pass_deletes(owner):
    almost = campaign(owner, "Almost")
    age(almost["id"], 29.5)  # Reaches 30 days before the first pass.
    assert owner.get("/api/workspaces/default/retention?days=30").json()["names"] == ["Almost"]
    keep(owner, 30)
    retention.tick(store(), at(1.01))
    assert names(owner) == set()


def test_a_day_passes_before_anything_is_deleted(owner):
    old = campaign(owner)
    age(old["id"], 100)
    keep(owner, 30)
    retention.tick(store(), at(0.9))
    assert names(owner) == {"Old"}
    keep(owner, None)
    retention.tick(store(), at(1.1))
    assert names(owner) == {"Old"}


def test_it_runs_once_a_day(owner):
    keep(owner, 30)
    retention.tick(store(), at(1.1))
    old = campaign(owner)
    age(old["id"], 100)
    retention.tick(store(), at(1.5))
    assert names(owner) == {"Old"}
    retention.tick(store(), at(2.2))
    assert names(owner) == set()


@pytest.mark.parametrize("act", ["run", "edit", "approve", "feedback", "resolve", "import", "watch", "unwatch", "hubspot", "outcome", "clear"])
def test_activity_keeps_a_campaign(owner, act):
    old = campaign(owner)
    draft = a_draft(owner, old)
    drafts = [item for summary in owner.get("/api/accounts", params={"campaign_id": old["id"]}).json()
              for item in owner.get(f"/api/accounts/{summary['id']}").json()["drafts"]]
    note = owner.post(f"/api/drafts/{draft['id']}/feedback", json={"body": "Hm", "change": True}).json() if act == "resolve" else None
    if act in ("outcome", "clear"):
        sent = next(item for item in drafts if item["channel"] == "email" and item["review"]["status"] == "pass")
        assert owner.post(f"/api/drafts/{sent['id']}/approve?accept_unsourced=true").is_success
    if act == "clear":
        assert owner.put(f"/api/drafts/{sent['id']}/outcome", json={"kind": "sent", "version": sent["version"]}).is_success
    if act == "unwatch":
        owner.put(f"/api/campaigns/{old['id']}/watch", json={"interval_hours": 168})
    age(old["id"], 100)
    with store().connect(write=True) as connection:
        connection.execute("UPDATE feedback SET created_at='2020-01-01'")
        connection.execute("UPDATE outcomes SET recorded_at='2020-01-01'")
    keep(owner, 30)
    assert owner.get("/api/workspaces/default/retention?days=30").json()["campaigns"] == (0 if act == "unwatch" else 1)
    if act == "run":
        answer = owner.post(f"/api/campaigns/{old['id']}/run")
    elif act == "edit":
        answer = owner.patch(f"/api/drafts/{draft['id']}", json={"body": draft["body"] + "\n\nCan we talk?"})
    elif act == "approve":
        ready = next(item for item in drafts if item["review"]["status"] == "pass")
        answer = owner.post(f"/api/drafts/{ready['id']}/approve?accept_unsourced=true")
    elif act == "feedback":
        answer = owner.post(f"/api/drafts/{draft['id']}/feedback", json={"body": "Hm", "change": False})
    elif act == "resolve":
        answer = owner.post(f"/api/feedback/{note['id']}/resolve")
    elif act == "import":
        answer = owner.post(f"/api/campaigns/{old['id']}/import", json={"companies": ["harborledger.example"]})
    elif act == "watch":
        answer = owner.put(f"/api/campaigns/{old['id']}/watch", json={"interval_hours": 168})
    elif act == "outcome":
        answer = owner.put(f"/api/drafts/{sent['id']}/outcome", json={"kind": "replied", "version": sent["version"]})
    elif act == "clear":
        answer = owner.delete(f"/api/drafts/{sent['id']}/outcome")
    elif act == "unwatch":
        answer = owner.delete(f"/api/campaigns/{old['id']}/watch")
    else:
        store().save_crm_sync(CrmSync(draft_id=draft["id"], version=1, account_id=draft["account_id"], company_id="1", company_created=False,
                                      note_id="1", synced_at=at(0).isoformat(timespec="milliseconds")))
        answer = None
    assert answer is None or answer.is_success, answer.text
    retention.tick(store(), at(2))
    assert names(owner) == {"Old"}


def test_a_watched_campaign_stays_active_however_long_ago_it_ran(owner):
    old = campaign(owner)
    owner.put(f"/api/campaigns/{old['id']}/watch", json={"interval_hours": 168})
    keep(owner, 30)
    retention.tick(store(), at(400))
    assert names(owner) == {"Old"}


def test_exporting_is_not_activity(owner):
    old = campaign(owner)
    age(old["id"], 100)
    owner.get("/api/export", params={"campaign_id": old["id"]})
    keep(owner, 30)
    retention.tick(store(), at(2))
    assert names(owner) == set()


def test_nothing_is_deleted_while_a_run_is_queued_or_running(owner):
    old, busy = campaign(owner, "Old"), campaign(owner, "Busy")
    age(old["id"], 100)
    keep(owner, 30)
    for status in ("queued", "running"):
        with store().connect(write=True) as connection:
            connection.execute("UPDATE runs SET status=? WHERE campaign_id=?", (status, busy["id"]))
        retention.tick(store(), at(2))
        assert names(owner) == {"Old", "Busy"}
    with store().connect(write=True) as connection:
        connection.execute("UPDATE runs SET status='completed' WHERE campaign_id=?", (busy["id"],))
    retention.tick(store(), at(2))  # The pass was still due: it waited, it did not skip a day.
    assert names(owner) == {"Busy"}


def test_use_that_arrives_during_a_pass_is_respected(owner, monkeypatch):
    first, second = campaign(owner, "First"), campaign(owner, "Second")
    age(first["id"], 200)
    age(second["id"], 100)
    keep(owner, 30)
    real, seen = Store.expire_campaign, []

    def interrupted(self, workspace_id, campaign_id, time):
        if seen:
            with self.connect(write=True) as connection:
                connection.execute("INSERT INTO watches VALUES (?, '{}')", (campaign_id,))
        seen.append(campaign_id)
        return real(self, workspace_id, campaign_id, time)

    monkeypatch.setattr(Store, "expire_campaign", interrupted)
    retention.tick(store(), at(2))
    assert len(seen) == 2 and len(names(owner)) == 1


def test_only_that_workspace_is_affected(owner):
    acme = owner.post("/api/workspaces", json={"name": "Acme"}).json()["id"]
    campaign(owner, "Theirs", ws(acme))
    campaign(owner, "Ours")
    keep(owner, 30, acme)
    retention.tick(store(), at(60))
    assert names(owner, ws(acme)) == set() and names(owner) == {"Ours"}


def test_one_workspaces_trouble_does_not_stop_the_others(owner, monkeypatch):
    acme = owner.post("/api/workspaces", json={"name": "Acme"}).json()["id"]
    campaign(owner, "Theirs", ws(acme))
    campaign(owner, "Ours")
    keep(owner, 30)
    keep(owner, 30, acme)
    real = Store.expire_campaign

    def broken(self, workspace_id, *rest):
        if workspace_id == "default":
            raise sqlite3.OperationalError("locked")
        return real(self, workspace_id, *rest)

    monkeypatch.setattr(Store, "expire_campaign", broken)
    retention.tick(store(), at(60))
    assert names(owner, ws(acme)) == set() and names(owner) == {"Ours"}


def test_only_an_owner_sees_or_changes_it(owner):
    member, viewer = join(owner, "ana@agency.example"), join(owner, "client@acme.example", "viewer")
    for client in (member, viewer):
        assert keep(client, 30).status_code == 403
        assert client.get("/api/workspaces/default/retention?days=30").status_code == 403
    outsider = owner.post("/api/workspaces", json={"name": "Acme"}).json()["id"]
    assert keep(member, 30, outsider).status_code == 404
    assert member.get(f"/api/workspaces/{outsider}/retention?days=30").status_code == 404


def test_the_change_is_in_the_audit_log_once(owner):
    keep(owner, 90)
    keep(owner, 90)
    keep(owner, None)
    changes = [item["summary"] for item in log(owner) if item["action"] == "workspace.retention_changed"]
    assert changes == ["Kept forever", "Deleted after 90 days without activity"]


def test_a_local_install_has_no_retention(client):
    assert client.put("/api/workspaces/default/retention", json={"keep_days": 30}).status_code == 404
    assert client.get("/api/workspaces/default/retention?days=30").status_code == 404


def test_usage_is_kept_and_a_suspended_company_loses_nothing(service, monkeypatch):
    from signalops.providers import LiveResearch

    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], []))
    from tests.test_companies import campaign as live_campaign
    from tests.test_companies import profile

    ana = register("ana@acme.example")
    assert profile(ana).status_code == 201
    created = live_campaign(ana).json()
    assert ana.post(f"/api/campaigns/{created['id']}/run").status_code == 202
    workspace = ana.get("/api/workspaces").json()[0]["id"]
    assert keep(ana, 30, workspace).status_code == 200
    company = store().companies()[0]
    store().change_company(company.id, CompanyChange(status="suspended"), "op")
    retention.tick(store(), at(60))
    assert store().companies()[0].campaigns == 1
    age(created["id"], 100)
    store().change_company(company.id, CompanyChange(status="active"), "op")
    retention.tick(store(), at(20))  # Reactivating counts as activity, so there is time to come back.
    assert store().companies()[0].campaigns == 1
    active = store().companies()[0].active_at
    retention.tick(store(), at(62))
    after = store().companies()[0]
    assert (after.campaigns, after.runs_used, after.active_at) == (0, 1, active)
    assert store().workspace(workspace).live_used == 1


def test_an_older_database_gains_the_setting(tmp_path):
    path = tmp_path / "old.sqlite3"
    Store(path).initialize()
    with sqlite3.connect(path) as connection:
        connection.executescript("ALTER TABLE workspaces DROP COLUMN keep_days; ALTER TABLE workspaces DROP COLUMN retention_at;"
                                 "DROP TABLE digests; DROP TABLE unsubscribe_links; DROP TABLE first_runs; PRAGMA user_version=0;")
    upgraded = Store(path)
    upgraded.initialize()
    assert upgraded.workspaces()[0].keep_days is None and upgraded.due_digests(datetime.now(UTC).isoformat()) == []
