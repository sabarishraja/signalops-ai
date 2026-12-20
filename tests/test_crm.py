"""HubSpot sync, against a recorded fake of the HubSpot API. No test reaches HubSpot."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from signalops import crm
from signalops.crm import CrmError, HubSpot
from tests.test_api import accounts, campaign_run, checked


class FakeHubSpot:
    def __init__(self, existing=None, fail_status=None):
        self.calls = []
        self.existing = existing
        self.fail_status = fail_status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, request.url.path, body, request.headers.get("Authorization")))
        if self.fail_status:
            return httpx.Response(self.fail_status, json={"message": "nope"})
        if request.url.path == "/crm/v3/objects/companies/search":
            return httpx.Response(200, json={"results": [{"id": self.existing}] if self.existing else []})
        if request.url.path == "/crm/v3/objects/companies":
            return httpx.Response(201, json={"id": "c-new"})
        if request.url.path == "/crm/v3/objects/notes":
            return httpx.Response(201, json={"id": "n-1"})
        return httpx.Response(404)


def client_for(fake):
    return HubSpot(token="pat-test", transport=httpx.MockTransport(fake))


def live_draft():
    from tests.test_agents import fixture_account

    account, _ = fixture_account()
    account.mode = "live"
    account.domain = "asterrelay.com"
    from signalops.agents import generate_drafts, verify_draft

    draft = generate_drafts(account)[0]
    draft.review = verify_draft(draft, account)
    draft.status = "approved"
    draft.approved_at = "2026-12-20T10:00:00+00:00"
    draft.body = draft.body + "\n<script>alert(1)</script>"
    return account, draft


def test_sync_creates_company_and_attaches_note_with_sources():
    fake = FakeHubSpot()
    account, draft = live_draft()
    sync = client_for(fake).sync(account, draft)
    assert (sync.company_id, sync.company_created, sync.note_id) == ("c-new", True, "n-1")
    paths = [call[1] for call in fake.calls]
    assert paths == ["/crm/v3/objects/companies/search", "/crm/v3/objects/companies", "/crm/v3/objects/notes"]
    assert all(call[3] == "Bearer pat-test" for call in fake.calls)
    search = fake.calls[0][2]
    assert search["filterGroups"][0]["filters"][0] == {"propertyName": "domain", "operator": "EQ", "value": "asterrelay.com"}
    note = fake.calls[2][2]
    association = note["associations"][0]
    assert association["to"] == {"id": "c-new"}
    assert association["types"][0] == {"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 190}
    body = note["properties"]["hs_note_body"]
    assert "<script>" not in body and "&lt;script&gt;" in body
    assert "https://aster-relay.example/" in body  # The cited sources go with the note.
    assert note["properties"]["hs_timestamp"] == "2026-12-20T10:00:00+00:00"


def test_existing_company_is_reused():
    fake = FakeHubSpot(existing="c-42")
    account, draft = live_draft()
    sync = client_for(fake).sync(account, draft)
    assert (sync.company_id, sync.company_created) == ("c-42", False)
    assert [call[1] for call in fake.calls] == ["/crm/v3/objects/companies/search", "/crm/v3/objects/notes"]


@pytest.mark.parametrize("status, words", [(401, "token"), (403, "scope"), (429, "rate limit"), (500, "HTTP 500")])
def test_errors_are_clear_and_recorded(status, words):
    hubspot = client_for(FakeHubSpot(fail_status=status))
    account, draft = live_draft()
    with pytest.raises(CrmError, match=words):
        hubspot.sync(account, draft)
    assert hubspot.status()["last_status"] == "failed"
    assert words in hubspot.status()["last_error"]


def test_demo_accounts_and_unapproved_drafts_are_never_sent():
    fake = FakeHubSpot()
    account, draft = live_draft()
    account.mode = "demo"
    with pytest.raises(CrmError, match="fictional"):
        client_for(fake).sync(account, draft)
    account.mode = "live"
    draft.status = "pending"
    with pytest.raises(CrmError, match="approved"):
        client_for(fake).sync(account, draft)
    assert fake.calls == []


@pytest.fixture
def crm_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "crm.sqlite3"))
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat-test")
    fake = FakeHubSpot()
    original = crm.HubSpot.from_env

    def from_env():
        hubspot = original()
        if hubspot:
            hubspot.transport = httpx.MockTransport(fake)
        return hubspot

    monkeypatch.setattr(crm.HubSpot, "from_env", staticmethod(from_env))
    from signalops.main import app

    return TestClient(app), app, fake


def make_live(app, account_id):
    store = app.state.workflow.store
    with store.connect(write=True) as connection:
        account = store.read_account(connection, account_id)
        account.mode = "live"
        account.domain = "asterrelay.com"
        store.write_account(connection, account)


def test_approval_sends_live_drafts_once_and_resend_is_idempotent(crm_client):
    client, app, fake = crm_client
    with client:
        assert client.get("/api/settings").json()["crm"]["configured"] is True
        campaign_id = campaign_run(client)
        top = accounts(client, campaign_id)[0]
        make_live(app, top["id"])
        draft = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"][0]
        checked(client.post(f"/api/drafts/{draft['id']}/approve"))
        notes = [call for call in fake.calls if call[1] == "/crm/v3/objects/notes"]
        assert len(notes) == 1
        syncs = client.get("/api/crm/syncs", params={"account_id": top["id"]}).json()
        assert [item["note_id"] for item in syncs] == ["n-1"]
        again = client.post(f"/api/drafts/{draft['id']}/crm")
        assert again.status_code == 200 and again.json()["note_id"] == "n-1"
        assert len([call for call in fake.calls if call[1] == "/crm/v3/objects/notes"]) == 1
        assert client.get("/api/settings").json()["crm"]["last_status"] == "synced"


def test_demo_approval_is_not_sent(crm_client):
    client, app, fake = crm_client
    with client:
        campaign_id = campaign_run(client)
        top = accounts(client, campaign_id)[0]
        draft = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"][0]
        checked(client.post(f"/api/drafts/{draft['id']}/approve"))
        assert fake.calls == []
        response = client.post(f"/api/drafts/{draft['id']}/crm")
        assert response.status_code == 409
        assert "fictional" in response.json()["detail"]


def test_crm_is_off_without_a_token_and_in_public_mode(client, tmp_path, monkeypatch):
    assert client.get("/api/settings").json()["crm"]["configured"] is False
    assert client.post("/api/drafts/anything/crm").status_code == 404
    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "public-crm.sqlite3"))
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat-test")
    monkeypatch.setenv("SIGNALOPS_PUBLIC", "1")
    monkeypatch.setenv("SIGNALOPS_HASH_SALT", "salt")
    from signalops.main import app

    with TestClient(app) as public:
        assert public.get("/api/settings").json()["crm"]["configured"] is False


def test_second_draft_reuses_the_company_despite_search_lag(crm_client):
    """HubSpot search lags new records; the fake never finds companies, so only the saved id prevents a duplicate."""
    client, app, fake = crm_client
    with client:
        campaign_id = campaign_run(client)
        top = accounts(client, campaign_id)[0]
        make_live(app, top["id"])
        drafts = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"]
        for draft in drafts[:2]:
            checked(client.post(f"/api/drafts/{draft['id']}/approve"))
        creates = [call for call in fake.calls if call[1] == "/crm/v3/objects/companies"]
        notes = [call for call in fake.calls if call[1] == "/crm/v3/objects/notes"]
        assert len(creates) == 1 and len(notes) == 2
        assert {note[2]["associations"][0]["to"]["id"] for note in notes} == {"c-new"}


def test_concurrent_sends_of_one_draft_add_one_note(crm_client):
    import threading

    from signalops.main import send_to_crm

    client, app, fake = crm_client
    with client:
        campaign_id = campaign_run(client)
        top = accounts(client, campaign_id)[0]
        make_live(app, top["id"])
        draft_id = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"][0]["id"]
        workflow = app.state.workflow
        with workflow.store.connect(write=True) as connection:  # Approved without triggering the background send.
            draft = workflow.store.read_draft(connection, draft_id)
            draft.status, draft.approved_at = "approved", "2026-12-20T10:00:00+00:00"
            workflow.store.write_draft(connection, draft)
        account = workflow.store.account(top["id"])
        threads = [threading.Thread(target=send_to_crm, args=(app.state.crm, workflow, account, draft)) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len([call for call in fake.calls if call[1] == "/crm/v3/objects/notes"]) == 1
