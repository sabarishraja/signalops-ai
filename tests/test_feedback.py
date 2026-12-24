"""Feedback on drafts: the one thing a client who only views may write."""

import pytest

from tests.people import OWNER, FakeSMTP, join, sign_in
from tests.test_audit import log, ready_draft


@pytest.fixture
def people(team):
    owner = sign_in(OWNER)
    return owner, join(owner, "client@acme.example", "viewer")


def say(client, draft_id, body="Please drop the last line.", change=True):
    return client.post(f"/api/drafts/{draft_id}/feedback", json={"body": body, "change": change})


def read(client, account, draft):
    return next(item for item in client.get(f"/api/accounts/{account['id']}").json()["drafts"] if item["id"] == draft["id"])


def test_a_request_from_a_client_holds_approval_until_resolved(people):
    owner, client = people
    account, draft = ready_draft(owner)
    sent = say(client, draft["id"])
    assert sent.status_code == 201, sent.text
    assert (sent.json()["author"], sent.json()["version"]) == ("client@acme.example", draft["version"])
    held = owner.post(f"/api/drafts/{draft['id']}/approve")
    assert held.status_code == 409 and "asked for a change" in held.json()["detail"]
    assert owner.get(f"/api/accounts/{account['id']}").json()["outreach_status"] != "approved"
    assert owner.post(f"/api/feedback/{sent.json()['id']}/resolve").json()["resolved_at"]
    assert owner.post(f"/api/drafts/{draft['id']}/approve").status_code == 200
    actions = [item["action"] for item in log(owner)]
    assert actions[:3] == ["draft.approved", "draft.change_resolved", "draft.change_requested"]


def test_a_comment_does_not_hold_approval(people):
    owner, client = people
    _, draft = ready_draft(owner)
    assert say(client, draft["id"], "Nice opening.", change=False).status_code == 201
    assert owner.post(f"/api/drafts/{draft['id']}/approve").status_code == 200


def test_a_viewer_cannot_resolve_or_use_feedback_to_change_anything_else(people):
    owner, client = people
    _, draft = ready_draft(owner)
    note = say(client, draft["id"]).json()
    assert client.post(f"/api/feedback/{note['id']}/resolve").status_code == 403
    assert client.post(f"/api/drafts/{draft['id']}/approve").status_code == 403


def test_feedback_stays_in_its_workspace(people):
    owner, client = people
    _, draft = ready_draft(owner)
    note = say(owner, draft["id"]).json()
    acme = {"X-SignalOps-Workspace": owner.post("/api/workspaces", json={"name": "Acme"}).json()["id"]}
    assert [item["id"] for item in client.get("/api/feedback").json()] == [note["id"]]
    assert owner.get("/api/feedback", headers=acme).json() == []
    assert owner.post(f"/api/feedback/{note['id']}/resolve", headers=acme).status_code == 404
    assert owner.post(f"/api/drafts/{draft['id']}/feedback", json={"body": "x", "change": False}, headers=acme).status_code == 404


def test_limits(people, monkeypatch):
    from signalops import store

    owner, client = people
    _, draft = ready_draft(owner)
    assert say(client, draft["id"], " ").status_code == 422
    assert say(client, draft["id"], "x" * 1001).status_code == 422
    monkeypatch.setattr(store, "MAX_FEEDBACK", 1)
    assert [say(client, draft["id"]).status_code for _ in range(2)] == [201, 409]


def test_only_people_give_feedback(people):
    owner, _ = people
    _, draft = ready_draft(owner)
    key = owner.post("/api/workspaces/default/keys", json={"name": "n8n", "role": "member"}).json()["key"]
    from tests.people import person

    script = person()
    script.headers["Authorization"] = "Bearer " + key
    assert say(script, draft["id"]).status_code == 403


def test_a_local_install_has_no_feedback(client):
    _, draft = ready_draft(client)
    assert client.get("/api/feedback").json() == []
    assert say(client, draft["id"]).status_code == 404


def test_feedback_downloads_with_the_workspace_and_outlives_its_author(people):
    owner, client = people
    _, draft = ready_draft(owner)
    say(client, draft["id"])
    client.request("DELETE", "/api/me", json={"email": "client@acme.example"})
    found = owner.get("/api/workspaces/default/download").json()["feedback"]
    assert [(item["author"], item["body"]) for item in found] == [("Former member", "Please drop the last line.")]


def test_a_request_on_an_approved_draft_withdraws_the_approval(people):
    """Otherwise it would still be exported, and it has left the review queue, so nobody would see the request."""
    owner, client = people
    account, draft = ready_draft(owner)
    owner.post(f"/api/drafts/{draft['id']}/approve")
    assert say(client, draft["id"], "Lovely.", change=False).status_code == 201
    assert read(owner, account, draft)["status"] == "approved"  # A comment changes nothing.
    assert say(client, draft["id"]).status_code == 201
    after = read(owner, account, draft)
    assert (after["status"], after["approved_at"], after["approved_by"]) == ("pending", None, None)
    assert after["body"] == draft["body"] and after["version"] == draft["version"]
    assert [item["action"] for item in log(owner)][:2] == ["draft.unapproved", "draft.change_requested"]
    assert draft["id"] in [item["id"] for entry in owner.get("/api/review").json() for item in entry["drafts"]]


def test_a_refused_request_leaves_the_approval_alone(people, monkeypatch):
    from signalops import store

    owner, client = people
    account, draft = ready_draft(owner)
    owner.post(f"/api/drafts/{draft['id']}/approve")
    monkeypatch.setattr(store, "MAX_FEEDBACK", 0)
    assert say(client, draft["id"]).status_code == 409
    assert read(owner, account, draft)["status"] == "approved"


def test_feedback_survives_a_new_run(people):
    owner, client = people
    account, draft = ready_draft(owner)
    note = say(client, draft["id"]).json()["id"]
    assert owner.post(f"/api/campaigns/{account['campaign_id']}/run").status_code == 202
    assert [item["id"] for item in owner.get("/api/feedback").json()] == [note]
    assert owner.post(f"/api/drafts/{draft['id']}/approve").status_code == 409


def test_new_sources_clear_who_approved(people):
    from signalops.main import app

    owner, _ = people
    account, draft = ready_draft(owner)
    owner.post(f"/api/drafts/{draft['id']}/approve")
    store = app.state.workflow.store
    saved = store.account(account["id"])
    saved.evidence[0].excerpt += " Changed since."
    with store.connect(write=True) as connection:
        store.write_account(connection, saved)
    owner.post(f"/api/campaigns/{account['campaign_id']}/run")
    after = read(owner, account, draft)
    assert (after["approved_at"], after["approved_by"]) == (None, None)


def sent_about_requests():
    return [(item["To"], item["Subject"], item.get_content()) for item in FakeSMTP.sent if "asked for a change" in item["Subject"]]


def test_owners_hear_about_a_request_once_an_hour(people, monkeypatch):
    from datetime import timedelta

    from signalops import accounts

    owner, client = people
    join(owner, "ana@agency.example")
    account, draft = ready_draft(owner)
    say(client, draft["id"], "Nice.", change=False)
    assert sent_about_requests() == []
    say(client, draft["id"], "SECRET-PLAN is confidential.")
    say(client, draft["id"], "And this too.")
    [(to, subject, body)] = sent_about_requests()
    assert to == OWNER and "client@acme.example" in subject
    assert account["name"] in body and "/app#review" in body
    assert "SECRET-PLAN" not in body  # The words stay in the app, behind sign-in.
    later = accounts.moment() + timedelta(hours=1)
    monkeypatch.setattr(accounts, "moment", lambda: later)
    say(client, draft["id"])
    assert len(sent_about_requests()) == 2


def test_owners_are_not_emailed_about_their_own_request(people):
    owner, _ = people
    _, draft = ready_draft(owner)
    say(owner, draft["id"])
    assert sent_about_requests() == []


def test_a_viewer_is_told_what_they_may_do(people):
    [message] = [item for item in FakeSMTP.sent if item["To"] == "client@acme.example" and "invited" in item["Subject"]]
    assert "leave feedback on drafts" in " ".join(message.get_content().split())
