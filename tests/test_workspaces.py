"""Client workspaces: every record belongs to one, and every read is scoped to the caller's."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from signalops.providers import LiveResearch
from tests.test_public import as_visitor, env


def ws(workspace_id):
    return {"X-SignalOps-Workspace": workspace_id}


def make_workspace(client, name="Acme (client)"):
    response = client.post("/api/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def run_campaign(client, headers, name="Client campaign"):
    campaign = client.post("/api/campaigns", json={"name": name, "account_limit": 2}, headers=headers)
    assert campaign.status_code == 201, campaign.text
    run = client.post(f"/api/campaigns/{campaign.json()['id']}/run", headers=headers)
    assert run.status_code == 202, run.text
    return campaign.json(), run.json()


def test_local_install_has_a_default_workspace_with_the_sample(client):
    listed = client.get("/api/workspaces").json()
    assert [item["id"] for item in listed] == ["default"]
    assert listed[0]["name"] == "My workspace"
    assert listed[0]["campaigns"] == 1
    assert listed[0]["deletable"] is False
    assert [item["workspace_id"] for item in client.get("/api/campaigns").json()] == ["default"]


def test_new_workspace_starts_empty_and_keeps_its_records_apart(client):
    acme = make_workspace(client)
    assert acme["id"] != "default" and acme["campaigns"] == 0
    assert client.get("/api/campaigns", headers=ws(acme["id"])).json() == []
    assert client.get("/api/accounts", headers=ws(acme["id"])).json() == []
    assert client.get("/api/runs", headers=ws(acme["id"])).json() == []
    assert client.get("/api/metrics", headers=ws(acme["id"])).json()["accounts_discovered"] == 0

    campaign, run = run_campaign(client, ws(acme["id"]))
    assert campaign["workspace_id"] == acme["id"]
    mine = client.get("/api/accounts", headers=ws(acme["id"])).json()
    assert mine and all(item["campaign_id"] == campaign["id"] for item in mine)

    default_accounts = client.get("/api/accounts").json()
    assert default_accounts and not {item["id"] for item in default_accounts} & {item["id"] for item in mine}
    assert campaign["id"] not in {item["id"] for item in client.get("/api/campaigns").json()}
    assert run["id"] not in {item["id"] for item in client.get("/api/runs").json()}


def test_records_of_another_workspace_look_absent(client):
    acme = make_workspace(client)
    campaign, run = run_campaign(client, ws(acme["id"]))
    account = client.get("/api/accounts", headers=ws(acme["id"])).json()[0]
    detail = client.get(f"/api/accounts/{account['id']}", headers=ws(acme["id"])).json()
    draft = detail["drafts"][0]

    assert client.get(f"/api/campaigns/{campaign['id']}").status_code == 404
    assert client.get(f"/api/accounts/{account['id']}").status_code == 404
    assert client.get(f"/api/runs/{run['id']}").status_code == 404
    assert client.post(f"/api/campaigns/{campaign['id']}/run").status_code == 404
    assert client.patch(f"/api/drafts/{draft['id']}", json={"body": "Changed."}).status_code == 404
    assert client.post(f"/api/drafts/{draft['id']}/approve").status_code == 404
    assert client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 24}).status_code == 404
    assert client.get("/api/export?format=json&approved_only=false").json() != []
    exported = client.get("/api/export?format=json&approved_only=false").json()
    assert campaign["id"] not in {row["campaign_id"] for row in exported}
    assert client.get(f"/api/export?format=json&approved_only=false&campaign_id={campaign['id']}").json() == []


def test_cookie_selects_the_workspace_like_the_header(client):
    acme = make_workspace(client)
    campaign, _ = run_campaign(client, ws(acme["id"]))
    client.cookies.set("signalops_workspace", acme["id"])
    try:
        assert [item["id"] for item in client.get("/api/campaigns").json()] == [campaign["id"]]
        # The header wins over the cookie, so an API client can address any workspace.
        assert campaign["id"] not in {item["id"] for item in client.get("/api/campaigns", headers=ws("default")).json()}
    finally:
        client.cookies.clear()


def test_unknown_workspace_is_404(client):
    response = client.get("/api/campaigns", headers=ws("no-such-workspace"))
    assert response.status_code == 404
    assert "Workspace" in response.json()["detail"]


def test_rename_and_validation(client):
    acme = make_workspace(client)
    renamed = client.patch(f"/api/workspaces/{acme['id']}", json={"name": "  Acme Corp  "})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Acme Corp"
    assert client.patch("/api/workspaces/default", json={"name": "Agency"}).json()["name"] == "Agency"
    assert client.post("/api/workspaces", json={"name": " "}).status_code == 422
    assert client.post("/api/workspaces", json={"name": "x" * 81}).status_code == 422
    assert client.patch("/api/workspaces/missing", json={"name": "Nope"}).status_code == 404


def test_workspace_limit(client, monkeypatch):
    from signalops import main

    monkeypatch.setattr(main, "MAX_WORKSPACES", 3)
    make_workspace(client, "Two")
    make_workspace(client, "Three")
    blocked = client.post("/api/workspaces", json={"name": "Four"})
    assert blocked.status_code == 409
    assert "3 workspaces" in blocked.json()["detail"]


def test_delete_removes_everything_in_the_workspace(client):
    acme = make_workspace(client)
    campaign, run = run_campaign(client, ws(acme["id"]))
    assert client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 24}, headers=ws(acme["id"])).status_code == 200
    assert client.delete("/api/workspaces/default").status_code == 409
    assert client.delete(f"/api/workspaces/{acme['id']}").status_code == 204
    assert [item["id"] for item in client.get("/api/workspaces").json()] == ["default"]
    assert client.get("/api/campaigns", headers=ws(acme["id"])).status_code == 404
    from signalops.main import app

    store = app.state.workflow.store
    assert store.campaign(campaign["id"]) is None
    assert store.run(run["id"]) is None
    assert store.watch(campaign["id"]) is None


def test_delete_waits_for_an_active_run(client):
    from signalops.main import app

    acme = make_workspace(client)
    campaign = client.post("/api/campaigns", json={"name": "Busy"}, headers=ws(acme["id"])).json()
    app.state.workflow.enqueue(campaign["id"])  # Queued, not executed.
    blocked = client.delete(f"/api/workspaces/{acme['id']}")
    assert blocked.status_code == 409
    assert "running" in blocked.json()["detail"]


def test_export_file_is_named_after_the_workspace(client):
    acme = make_workspace(client, "Acme & Sons (EU)")
    response = client.get("/api/export?format=csv", headers=ws(acme["id"]))
    assert 'filename="signalops-acme-sons-eu-outreach.csv"' in response.headers["content-disposition"]
    assert 'filename="signalops-my-workspace-outreach.json"' in client.get("/api/export?format=json").headers["content-disposition"]


def test_campaign_cannot_use_another_workspaces_profile(client):
    from signalops.main import app
    from signalops.sellers import load_sellers

    acme = make_workspace(client)
    profile = load_sellers(None)["lumen"].model_copy(update={"id": "acme-profile", "name": "Acme profile"})
    app.state.workflow.store.save_seller_profile(profile, None, acme["id"])
    seller_ids = lambda headers=None: {item["id"] for item in client.get("/api/settings", headers=headers).json()["sellers"]}  # noqa: E731
    assert "acme-profile" in seller_ids(ws(acme["id"]))
    assert "acme-profile" not in seller_ids()
    refused = client.post("/api/campaigns", json={"name": "Wrong", "seller_profile": "acme-profile"})
    assert refused.status_code == 422
    assert client.delete("/api/sellers/acme-profile").status_code == 404
    assert client.post("/api/campaigns", json={"name": "Right", "seller_profile": "acme-profile"},
                       headers=ws(acme["id"])).status_code == 201


def test_old_database_is_migrated_into_workspaces(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE campaigns (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, mode TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE seller_profiles (id TEXT PRIMARY KEY, owner TEXT, created_at TEXT NOT NULL, payload TEXT NOT NULL);
    """)
    base = {"mode": "demo", "created_at": "2026-12-01T00:00:00+00:00"}
    connection.execute("INSERT INTO campaigns VALUES ('local', '2026-12-01', 'demo', ?)",
                       (json.dumps({**base, "id": "local", "name": "Local"}),))
    connection.execute("INSERT INTO campaigns VALUES ('visited', '2026-12-01', 'demo', ?)",
                       (json.dumps({**base, "id": "visited", "name": "Visitor", "owner": "ab" * 32}),))
    connection.commit()
    connection.close()

    from signalops.store import Store

    store = Store(path)
    store.initialize()
    assert store.campaign("local").workspace_id == "default"
    assert store.campaign("visited").workspace_id == "visitor-" + ("ab" * 12)
    assert [item.id for item in store.campaigns("default")] == ["local"]
    assert [item.name for item in store.workspaces()] == ["My workspace"]
    store.initialize()  # Idempotent.
    assert [item.id for item in store.campaigns("default")] == ["local"]


@pytest.fixture
def public_client(tmp_path, monkeypatch):
    env(monkeypatch, tmp_path)
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], ["No network in tests."]))
    from signalops.main import app

    with TestClient(app) as http:
        yield http


def test_public_visitors_cannot_see_each_others_research(public_client):
    alice, bob = as_visitor("1.1.1.1"), as_visitor("2.2.2.2")
    campaign, run = run_campaign(public_client, alice, "Alice's targets")
    alice_accounts = public_client.get("/api/accounts", headers=alice).json()
    own = [item for item in alice_accounts if item["campaign_id"] == campaign["id"]]
    assert own

    bob_campaigns = public_client.get("/api/campaigns", headers=bob).json()
    assert campaign["id"] not in {item["id"] for item in bob_campaigns}
    assert any(item["is_sample"] for item in bob_campaigns)  # The shared sample stays visible.
    assert not {item["id"] for item in own} & {item["id"] for item in public_client.get("/api/accounts", headers=bob).json()}
    assert public_client.get(f"/api/accounts/{own[0]['id']}", headers=bob).status_code == 404
    assert public_client.get(f"/api/campaigns/{campaign['id']}", headers=bob).status_code == 404
    assert public_client.get(f"/api/runs/{run['id']}", headers=bob).status_code == 404
    assert run["id"] not in {item["id"] for item in public_client.get("/api/runs", headers=bob).json()}
    exported = public_client.get("/api/export?format=json&approved_only=false", headers=bob).json()
    assert campaign["id"] not in {row["campaign_id"] for row in exported}


def test_public_visitor_has_one_fixed_workspace(public_client):
    alice = as_visitor("1.1.1.1")
    listed = public_client.get("/api/workspaces", headers=alice).json()
    assert len(listed) == 1 and listed[0]["id"].startswith("visitor-")
    assert listed[0]["name"] == "Your demo workspace"
    assert listed[0]["deletable"] is False
    assert public_client.post("/api/workspaces", json={"name": "Mine"}, headers=alice).status_code == 403
    assert public_client.patch(f"/api/workspaces/{listed[0]['id']}", json={"name": "X"}, headers=alice).status_code == 403
    assert public_client.delete(f"/api/workspaces/{listed[0]['id']}", headers=alice).status_code == 403
    # A visitor cannot step into someone else's workspace with the header or the cookie.
    campaign, _ = run_campaign(public_client, alice, "Alice's targets")
    bob_workspace = public_client.get("/api/workspaces", headers=as_visitor("2.2.2.2")).json()[0]["id"]
    sneaky = {**as_visitor("2.2.2.2"), **ws(listed[0]["id"])}
    assert campaign["id"] not in {item["id"] for item in public_client.get("/api/campaigns", headers=sneaky).json()}
    assert bob_workspace != listed[0]["id"]


def test_query_parameter_selects_the_workspace_for_download_links(client):
    acme = make_workspace(client)
    campaign, _ = run_campaign(client, ws(acme["id"]))
    client.cookies.set("signalops_workspace", "default")  # Another tab's last choice.
    try:
        rows = client.get(f"/api/export?format=json&approved_only=false&workspace={acme['id']}").json()
        assert rows and {row["campaign_id"] for row in rows} == {campaign["id"]}
    finally:
        client.cookies.clear()


def test_every_change_route_refuses_another_workspace(client):
    from signalops.main import app

    acme = make_workspace(client)
    campaign, run = run_campaign(client, ws(acme["id"]))
    account = client.get("/api/accounts", headers=ws(acme["id"])).json()[0]
    draft = client.get(f"/api/accounts/{account['id']}", headers=ws(acme["id"])).json()["drafts"][0]
    attempts = [
        client.post(f"/api/campaigns/{campaign['id']}/import", json={"companies": ["northstar.example"]}),
        client.post(f"/api/runs/{run['id']}/retry"),
        client.post(f"/api/runs/{run['id']}/cancel"),
        client.post(f"/api/drafts/{draft['id']}/regenerate"),
        client.delete(f"/api/campaigns/{campaign['id']}/watch"),
        client.post("/api/alerts/read", json={"campaign_id": campaign["id"]}),
        client.get(f"/api/crm/syncs?account_id={account['id']}"),
    ]
    assert [item.status_code for item in attempts] == [404] * len(attempts)
    assert client.get(f"/api/alerts?campaign_id={campaign['id']}").json() == []
    assert client.get(f"/api/metrics?campaign_id={campaign['id']}").json()["accounts_discovered"] == 0
    from signalops import monitor

    app.state.workflow.store.save_watch(monitor.new_watch(campaign["id"], 24))
    assert campaign["id"] not in {item["campaign_id"] for item in client.get("/api/watches").json()}
    assert campaign["id"] in {item["campaign_id"] for item in client.get("/api/watches", headers=ws(acme["id"])).json()}


def test_delete_removes_accounts_drafts_alerts_and_profiles(client):
    from signalops.main import app
    from signalops.sellers import load_sellers

    store = app.state.workflow.store
    acme = make_workspace(client)
    profile = load_sellers(None)["lumen"].model_copy(update={"id": "acme-only", "name": "Acme only"})
    store.save_seller_profile(profile, None, acme["id"])
    campaign, _ = run_campaign(client, ws(acme["id"]))
    account = client.get("/api/accounts", headers=ws(acme["id"])).json()[0]
    draft_id = client.get(f"/api/accounts/{account['id']}", headers=ws(acme["id"])).json()["drafts"][0]["id"]
    assert client.delete(f"/api/workspaces/{acme['id']}").status_code == 204
    with store.connect() as connection:
        assert store.read_account(connection, account["id"]) is None
        assert store.read_draft(connection, draft_id) is None
    assert store.alerts(campaign["id"]) == []
    assert store.seller_profile("acme-only") is None


def test_migration_is_one_transaction(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE campaigns (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, mode TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE seller_profiles (id TEXT PRIMARY KEY, owner TEXT, created_at TEXT NOT NULL, payload TEXT NOT NULL);
    """)
    connection.execute("INSERT INTO campaigns VALUES ('visited', '2026-12-01', 'demo', ?)", (json.dumps(
        {"id": "visited", "name": "Visitor", "mode": "demo", "created_at": "2026-12-01", "owner": "cd" * 32}),))
    connection.execute("INSERT INTO seller_profiles VALUES ('theirs', ?, '2026-12-01', '{}')", ("cd" * 32,))
    connection.execute("INSERT INTO seller_profiles VALUES ('mine', NULL, '2026-12-01', '{}')")
    connection.commit()
    connection.close()

    from signalops.store import Store

    original = Store._migrate_workspaces

    def fail_after(connection):
        original(connection)
        raise RuntimeError("disk full")

    monkeypatch.setattr(Store, "_migrate_workspaces", staticmethod(fail_after))
    with pytest.raises(RuntimeError):
        Store(path).initialize()
    columns = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(campaigns)")}
    assert "workspace_id" not in columns  # Rolled back with the rest, so the next start migrates again.

    monkeypatch.setattr(Store, "_migrate_workspaces", staticmethod(original))
    store = Store(path)
    store.initialize()
    assert store.campaign("visited").workspace_id == "visitor-" + "cd" * 12
    rows = dict(sqlite3.connect(path).execute("SELECT id, workspace_id FROM seller_profiles").fetchall())
    assert rows == {"theirs": "visitor-" + "cd" * 12, "mine": "default"}


def test_campaign_with_a_profile_from_another_workspace_fails_clearly(client):
    from signalops.main import app
    from signalops.sellers import load_sellers

    store = app.state.workflow.store
    acme = make_workspace(client)
    profile = load_sellers(None)["lumen"].model_copy(update={"id": "acme-profile", "name": "Acme profile"})
    store.save_seller_profile(profile, None, acme["id"])
    campaign = client.post("/api/campaigns", json={"name": "Right", "seller_profile": "acme-profile"},
                           headers=ws(acme["id"])).json()
    with store.connect(write=True) as connection:  # As an old database could have left it.
        connection.execute("UPDATE seller_profiles SET workspace_id='default' WHERE id='acme-profile'")
    run = client.post(f"/api/campaigns/{campaign['id']}/run", headers=ws(acme["id"])).json()
    finished = client.get(f"/api/runs/{run['id']}", headers=ws(acme["id"])).json()
    errors = [step["error"] for step in finished["steps"] if step.get("error")]
    assert finished["status"] in ("failed", "partial")
    assert any("seller profile is missing" in error for error in errors)


def test_public_visitor_cannot_change_another_visitors_records(public_client):
    alice, bob = as_visitor("1.1.1.1"), as_visitor("2.2.2.2")
    campaign, run = run_campaign(public_client, alice, "Alice's targets")
    account = next(item for item in public_client.get("/api/accounts", headers=alice).json()
                   if item["campaign_id"] == campaign["id"])
    draft = public_client.get(f"/api/accounts/{account['id']}", headers=alice).json()["drafts"][0]
    attempts = [
        public_client.post(f"/api/campaigns/{campaign['id']}/run", headers=bob),
        public_client.post(f"/api/campaigns/{campaign['id']}/import", json={"companies": ["x.example"]}, headers=bob),
        public_client.post(f"/api/runs/{run['id']}/retry", headers=bob),
        public_client.post(f"/api/runs/{run['id']}/cancel", headers=bob),
        public_client.patch(f"/api/drafts/{draft['id']}", json={"body": "Changed."}, headers=bob),
        public_client.post(f"/api/drafts/{draft['id']}/approve", headers=bob),
        public_client.post(f"/api/drafts/{draft['id']}/regenerate", headers=bob),
        public_client.put(f"/api/campaigns/{campaign['id']}/watch", json={"interval_hours": 1}, headers=bob),
    ]
    assert [item.status_code for item in attempts] == [404] * len(attempts)


def test_public_visitors_cannot_add_companies_to_the_shared_sample(public_client):
    sample = next(item for item in public_client.get("/api/campaigns", headers=as_visitor("1.1.1.1")).json()
                  if item["is_sample"])
    response = public_client.post(f"/api/campaigns/{sample['id']}/import", json={"companies": ["x.example"]},
                                  headers=as_visitor("1.1.1.1"))
    assert response.status_code == 403
    assert "shared" in response.json()["detail"]
