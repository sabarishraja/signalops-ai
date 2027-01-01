"""The audit log: who did what, kept with the workspace."""

import json

from tests.people import OWNER, join, sign_in


def log(client, **params):
    response = client.get("/api/audit", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def ready_draft(client):
    for item in client.get("/api/accounts").json():
        for draft in client.get(f"/api/accounts/{item['id']}").json()["drafts"]:
            if draft["status"] == "pending" and draft["review"]["status"] == "pass" and \
                    not [line for line in draft["review"]["lines"] if line["kind"] == "unsupported"]:
                return item, draft
    raise AssertionError("The sample has no draft ready to approve.")


def test_an_approval_records_who_made_it(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    ana.patch("/api/me", json={"name": "Ana Silva"})
    account, draft = ready_draft(ana)
    approved = ana.post(f"/api/drafts/{draft['id']}/approve").json()
    me = ana.get("/api/session").json()["user"]["id"]
    assert approved["approved_by"] == me
    event = log(owner)[0]
    assert (event["action"], event["actor"], event["target_id"]) == ("draft.approved", "Ana Silva", draft["id"])
    assert account["name"] in event["summary"]
    undone = ana.post(f"/api/drafts/{draft['id']}/unapprove").json()
    assert undone["approved_by"] is None
    assert log(owner)[0]["action"] == "draft.unapproved"


def test_confirming_a_line_without_a_source_is_recorded(client):
    _, draft = ready_draft(client)
    client.patch(f"/api/drafts/{draft['id']}", json={"body": draft["body"] + "\n\nWe doubled revenue at forty banks last year."})
    assert client.post(f"/api/drafts/{draft['id']}/approve?accept_unsourced=true").status_code == 200
    assert "1 line confirmed without a source" in log(client)[0]["summary"]


def test_repeating_an_approval_adds_nothing(client):
    _, draft = ready_draft(client)
    client.post(f"/api/drafts/{draft['id']}/approve")
    client.post(f"/api/drafts/{draft['id']}/approve")
    assert [item["action"] for item in log(client)].count("draft.approved") == 1


def test_local_use_is_recorded_without_accounts(client):
    client.post("/api/campaigns", json={"name": "Local"})
    event = log(client)[0]
    assert (event["action"], event["actor"], event["summary"]) == ("campaign.created", "Local user", "Local")


def test_team_changes_are_recorded(team):
    owner = sign_in(OWNER)
    join(owner, "ana@agency.example")
    created = owner.post("/api/workspaces/default/keys", json={"name": "n8n", "role": "viewer"}).json()
    owner.delete(f"/api/workspaces/default/keys/{created['id']}")
    owner.get("/api/export")
    actions = [item["action"] for item in log(owner)]
    assert actions[:5] == ["export.downloaded", "key.revoked", "key.created", "member.joined", "member.invited"]
    assert created["key"] not in json.dumps(log(owner))


def test_a_script_is_named_by_its_key(team):
    owner = sign_in(OWNER)
    key = owner.post("/api/workspaces/default/keys", json={"name": "n8n", "role": "member"}).json()["key"]
    owner.post("/api/campaigns", json={"name": "Automated"}, headers={"Authorization": "Bearer " + key})
    assert log(owner)[0]["actor"] == "API key: n8n"


def test_a_saved_token_never_reaches_the_log(client, monkeypatch):
    from cryptography.fernet import Fernet

    from signalops.integrations import Vault
    from signalops.main import app

    app.state.integrations.vault = Vault(Fernet.generate_key().decode())
    assert client.put("/api/workspaces/default/integrations", json={"hubspot_token": "pat-secret"}).status_code == 200
    event = log(client)[0]
    assert event["action"] == "integrations.changed" and "HubSpot token" in event["summary"]
    assert "pat-secret" not in json.dumps(event)


def test_a_deleted_person_becomes_a_former_member(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    ana.post("/api/campaigns", json={"name": "Ana's"})
    ana.request("DELETE", "/api/me", json={"email": "ana@agency.example"})
    assert next(item for item in log(owner) if item["action"] == "campaign.created")["actor"] == "Former member"
    assert "ana@agency.example" not in json.dumps(log(owner))


def test_the_log_is_paged_filtered_and_kept_apart(client):
    other = client.post("/api/workspaces", json={"name": "Acme"}).json()["id"]
    for number in range(5):
        client.post("/api/campaigns", json={"name": f"Campaign {number}"})
    first = log(client, limit=2)
    assert [item["summary"] for item in first] == ["Campaign 4", "Campaign 3"]
    assert [item["summary"] for item in log(client, limit=2, before=first[-1]["id"])] == ["Campaign 2", "Campaign 1"]
    assert {item["action"] for item in log(client, area="campaign")} == {"campaign.created"}
    names = [item["summary"] for item in client.get("/api/audit", headers={"X-SignalOps-Workspace": other}).json()]
    assert names == ["Acme"]


def test_the_log_downloads_as_csv(client):
    client.post("/api/campaigns", json={"name": "=HYPERLINK(1)"})
    response = client.get("/api/audit/export")
    assert response.headers["content-type"].startswith("text/csv")
    lines = response.text.splitlines()
    assert lines[0] == "at,actor,action,target_id,summary" and "'=HYPERLINK(1)" in lines[1]


def test_a_workspace_downloads_whole(client):
    data = client.get("/api/workspaces/default/download")
    assert "signalops-my-workspace-data.json" in data.headers["content-disposition"]
    body = data.json()
    assert set(body) == {"workspace", "exported_at", "members", "campaigns", "accounts", "runs", "seller_profiles", "watches", "alerts", "feedback", "audit",
                         "agents", "signal_marks", "contacts", "do_not_contact", "writing_rules", "company_details", "terms_accepted", "outcomes"}
    assert body["accounts"][0]["drafts"] and body["runs"][0]["steps"]


def test_demo_visitors_are_not_recorded(make_client):
    http, app = make_client(public_mode=True)
    with http:
        http.post("/api/campaigns", json={"name": "Visitor"})
        assert http.get("/api/audit").status_code == 403
        with app.state.workflow.store.connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 0
