"""Contacts: Hunter's answers are checked, searches are never repeated by accident, and do-not-contact always wins."""

import csv
import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import httpx
import pytest
from cryptography.fernet import Fernet

from signalops import contact_routes, contacts, integrations, providers
from signalops.contacts import ContactError, Hunter
from signalops.models import Account, Campaign, CampaignInput, Contact, Persona
from signalops.providers import LiveResearch, ProviderError
from tests.people import OWNER, join, sign_in
from tests.test_public import as_visitor, env
from tests.test_review import approvable, approve
from tests.test_api import campaign_run
from tests.test_workspaces import make_workspace, ws

KEY = "hunter-secret-key-123"


def entry(email="ana.silva@acme.example", **changes):
    return {
        "value": email, "type": "personal", "confidence": 92, "first_name": "Ana", "last_name": "Silva",
        "position": "Head of Platform Engineering", "linkedin": "ana-silva", "phone_number": "+1 555 0100",
        "verification": {"date": "2026-11-02", "status": "valid"},
        "sources": [{"domain": "acme.example", "uri": "https://acme.example/team", "extracted_on": "2026-01-01",
                     "last_seen_on": "2026-10-01", "still_on_page": True}],
        **changes,
    }


class FakeHunter:
    """Hunter's API behind a mock transport. `rows` is what the next search returns."""

    def __init__(self):
        self.requests, self.rows, self.companies, self.reply = [], [entry()], [], None
        self.during = lambda: None

    def __call__(self, request):
        self.requests.append(request)
        self.during()
        if self.reply:
            return self.reply
        if request.url.path == "/v2/discover":
            return httpx.Response(200, json={"data": self.companies})
        return httpx.Response(200, json={"data": {"domain": "acme.example", "pattern": "{first}.{last}", "emails": self.rows}})

    def client(self, key=KEY):
        return Hunter(key, transport=httpx.MockTransport(self))


@pytest.fixture
def hunter(monkeypatch):
    fake = FakeHunter()
    monkeypatch.setattr(contacts.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(integrations, "Hunter", partial(Hunter, transport=httpx.MockTransport(fake)))
    monkeypatch.setenv("HUNTER_API_KEY", KEY)
    monkeypatch.setenv("SIGNALOPS_SECRET_KEY", Fernet.generate_key().decode())
    return fake


def persona(role="Director of Platform Engineering"):
    return Persona(role=role, responsibilities="r", priorities="p", concerns="c", angle="a", questions=["q"])


def make_account(**changes):
    return Account(**{
        "id": "a1", "campaign_id": "c1", "name": "Acme & Co", "domain": "acme.example", "industry": "", "description": "", "mode": "live",
        "created_at": "2026-12-07", "updated_at": "2026-12-07", "geography": "", "size": "", "discovery_reason": "", "origin": "", "urls": [],
        "personas": [persona(), persona("Head of AI")], **changes})


def live_account(client, workspace="default", name="Acme", **changes):
    """A researched live account, saved without running research."""
    store = client.app.state.workflow.store
    campaign = store.create_campaign(CampaignInput(name=name, mode="live", urls=["https://acme.example/"]), workspace_id=workspace)
    account = make_account(id="live-" + campaign.id, campaign_id=campaign.id, name=name, **changes)
    with store.connect(write=True) as connection:
        store.write_account(connection, account)
    return account.id


def find(client, account, again=False, **options):
    return client.post(f"/api/accounts/{account}/contacts/find", json={"again": again}, **options)


def ok(response):
    assert response.is_success, response.text
    return response.json()


def listed(client, account, **options):
    return ok(client.get(f"/api/accounts/{account}/contacts", **options))


# ---- The Hunter client -------------------------------------------------------------------------

def test_a_search_sends_the_documented_request_and_reads_a_person():
    fake = FakeHunter()
    found = fake.client().people(make_account(), ["Director of Platform, Engineering", "Head of AI"])
    request = fake.requests[0]
    assert request.method == "GET" and str(request.url).startswith("https://api.hunter.io/v2/domain-search?")
    assert dict(request.url.params) == {"domain": "acme.example", "job_titles": "Director of Platform Engineering,Head of AI",
                                        "type": "personal", "limit": "5", "required_field": "full_name"}
    assert request.headers["x-api-key"] == KEY and KEY not in str(request.url)
    person = found[0]
    assert (person.email, person.first_name, person.last_name, person.confidence) == ("ana.silva@acme.example", "Ana", "Silva", 92)
    assert (person.verification, person.verified_on) == ("valid", "2026-11-02")
    assert person.linkedin == "https://www.linkedin.com/in/ana-silva"
    assert person.role == "Director of Platform, Engineering"
    assert [item.model_dump() for item in person.sources] == [{"url": "https://acme.example/team", "seen_on": "2026-10-01"}]
    assert "555" not in person.model_dump_json()


@pytest.mark.parametrize("row", [
    entry("ana@other.example"), entry("ana@notacme.example"), entry("ana@acme.example.evil.example"), entry("not an address"),
    entry("<b>@acme.example"), entry(type="generic"), entry(None), entry({"a": 1}), "text", None, 7, [],
])
def test_addresses_that_do_not_belong_are_dropped(row):
    fake = FakeHunter()
    fake.rows = [row, entry("ok@mail.acme.example")]
    assert [item.email for item in fake.client().people(make_account(), ["CTO"])] == ["ok@mail.acme.example"]


def test_hostile_values_are_cleaned():
    fake = FakeHunter()
    fake.rows = [entry(
        first_name="A" * 5000, last_name="Sil\u202eva\x00\n<script>", position=["x"], confidence=900, linkedin="https://evil.example/in/ana",
        verification={"date": "soon", "status": "certified"},
        sources=[{"uri": "javascript:alert(1)"}, {"uri": "http://127.0.0.1/"}, {"uri": 5}, None,
                 *[{"uri": f"https://acme.example/{number}", "last_seen_on": 5} for number in range(30)]],
    ), entry("ANA.silva@ACME.example")]
    ana, upper = fake.client().people(make_account(), ["CTO"])[0], fake.client().people(make_account(), ["CTO"])
    assert len(ana.first_name) == 80 and ana.last_name == "Sil va <script>" and ana.title == "" and ana.role == ""
    assert ana.confidence is None and ana.linkedin == "" and ana.verification == "unknown" and ana.verified_on is None
    assert len(ana.sources) == 5 and all(item.url.startswith("https://acme.example/") and item.seen_on is None for item in ana.sources)
    assert len(upper) == 1  # One person for one address, whatever its spelling.


@pytest.mark.parametrize("value, expected", [
    ("https://www.linkedin.com/in/ana-silva/", "https://www.linkedin.com/in/ana-silva"),
    ("http://pt.linkedin.com/in/ana?x=1", "https://www.linkedin.com/in/ana"), ("ana-silva", "https://www.linkedin.com/in/ana-silva"),
    ("https://linkedin.com.evil.example/in/ana", ""), ("https://evil.example/linkedin.com/in/ana", ""), ("javascript:alert(1)", ""),
    ("ana/../../x", ""), (None, ""), (5, ""),
])
def test_linkedin_addresses_lead_only_to_linkedin(value, expected):
    assert contacts.linkedin_url(value) == expected


@pytest.mark.parametrize("data", [None, [], {}, {"emails": None}, {"emails": {}}, {"domain": None, "emails": []}])
def test_nobody_found_is_an_empty_list_not_a_guess(data):
    client = Hunter(KEY, transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": data})))
    assert client.people(make_account(), ["CTO"]) == []


@pytest.mark.parametrize("code, body, status, words", [
    (400, {}, 502, "could not use this search"), (401, {}, 409, "rejected the key"), (403, {}, 502, "too many requests"),
    (403, {"errors": [{"id": "no_discover_access"}]}, 409, "plan does not include"), (429, {}, 409, "no searches left"),
    (451, {}, 409, "Nothing was stored"), (503, {}, 502, "HTTP 503"), (302, {}, 502, "HTTP 302"), (401, "junk", 409, "rejected the key"),
])
def test_refusals_are_plain_and_never_repeat_hunters_text(monkeypatch, code, body, status, words):
    monkeypatch.setattr(contacts.time, "sleep", lambda seconds: None)
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(code, json={"secret": "their text", **body} if isinstance(body, dict) else body)

    with pytest.raises(ContactError, match=words) as error:
        Hunter(KEY, transport=httpx.MockTransport(answer)).people(make_account(), ["CTO"])
    assert error.value.status == status and KEY not in str(error.value) and "their text" not in str(error.value)
    assert len(seen) == (2 if code >= 500 else 1)


def test_network_failures_large_answers_and_odd_keys_are_safe(monkeypatch):
    monkeypatch.setattr(contacts.time, "sleep", lambda seconds: None)
    calls = []

    def down(request):
        calls.append(1)
        raise httpx.ConnectError("no route for " + KEY)

    with pytest.raises(ContactError, match="could not be reached") as error:
        Hunter(KEY, transport=httpx.MockTransport(down)).people(make_account(), ["CTO"])
    assert len(calls) == 2 and KEY not in str(error.value)
    calls.clear()

    def lost(request):
        calls.append(1)
        raise httpx.ReadTimeout("late")

    with pytest.raises(ContactError, match="may have used credits"):  # Hunter may have charged for it, so it is not sent again.
        Hunter(KEY, transport=httpx.MockTransport(lost)).people(make_account(), ["CTO"])
    assert len(calls) == 1
    with pytest.raises(ContactError, match="too much data"):
        Hunter(KEY, transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 1_000_001))).people(make_account(), ["CTO"])
    with pytest.raises(ContactError, match="unreadable"):
        Hunter(KEY, transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"<html>"))).people(make_account(), ["CTO"])
    with pytest.raises(ContactError) as error:
        FakeHunter().client("clé-secrète").people(make_account(), ["CTO"])
    assert "secr" not in str(error.value)
    assert KEY not in repr(Hunter(KEY))


# ---- Finding, keeping and choosing ---------------------------------------------------------------

def test_find_shows_people_and_never_the_key(hunter, client):
    account = live_account(client, name="Acme & Co")
    before = listed(client, account)
    assert before["contacts"] == [] and before["searched_at"] is None and before["available"] and before["provider"] == "hunter"
    assert before["reason"] == ""
    assert before["linkedin_searches"][1] == {
        "role": "Head of AI", "url": "https://www.linkedin.com/search/results/people/?keywords=Acme%20%26%20Co%20Head%20of%20AI"}
    found = find(client, account)
    assert ok(found)["contacts"][0]["email"] == "ana.silva@acme.example" and found.json()["searched_at"]
    ok(client.put("/api/workspaces/default/integrations", json={"hunter_key": "another-secret"}))
    texts = [found.text, *(client.get(path).text for path in (
        f"/api/accounts/{account}/contacts", "/api/settings", "/api/workspaces/default/integrations", "/api/workspaces/default/audit"))]
    assert not any(KEY in text or "another-secret" in text for text in texts)


def test_a_second_search_within_30_days_needs_a_confirmation(hunter, client):
    account = live_account(client)
    first = ok(find(client, account))["contacts"][0]
    ok(client.post(f"/api/contacts/{first['id']}/choose", json={"chosen": True}))
    assert find(client, account).status_code == 409 and len(hunter.requests) == 1
    assert client.post(f"/api/accounts/{account}/contacts/find").status_code == 409  # No body means no confirmation.
    hunter.rows = [entry(position="CTO"), entry("ben@acme.example", first_name="Ben")]
    again = ok(find(client, account, again=True))["contacts"]
    assert [(item["email"], item["chosen"]) for item in again] == [("ana.silva@acme.example", True), ("ben@acme.example", False)]
    assert again[0]["id"] == first["id"] and again[0]["title"] == "CTO"
    with client.app.state.workflow.store.connect(write=True) as connection:
        connection.execute("UPDATE contact_searches SET at='2026-01-01T00:00:00.000+00:00'")
    ok(find(client, account))
    assert len(hunter.requests) == 3


def test_a_chosen_address_that_stopped_working_is_no_longer_chosen(hunter, client):
    account = live_account(client)
    person = ok(find(client, account))["contacts"][0]
    ok(client.post(f"/api/contacts/{person['id']}/choose", json={"chosen": True}))
    hunter.rows = [entry(verification={"status": "invalid"})]
    assert ok(find(client, account, again=True))["contacts"][0]["chosen"] is False


def test_nobody_matching_is_said_and_not_searched_again(hunter, client):
    account = live_account(client)
    hunter.rows = []
    answer = ok(find(client, account))
    assert answer["contacts"] == [] and "nobody" in answer["reason"] and answer["available"]
    assert len(hunter.requests) == 1
    assert "Nobody matched" in listed(client, account)["reason"]


def test_a_search_needs_a_key_a_domain_and_roles(hunter, client):
    other = make_workspace(client)["id"]
    foreign = live_account(client, other)
    answer = find(client, foreign, headers=ws(other))
    assert answer.status_code == 404 and "Hunter is not connected" in answer.json()["detail"]
    assert listed(client, foreign, headers=ws(other))["provider"] is None
    assert find(client, live_account(client, domain="abc.invalid")).status_code == 409
    blocked = live_account(client, personas=[])
    assert find(client, blocked).status_code == 409 and listed(client, blocked)["available"] is False
    assert hunter.requests == []


def test_failures_are_passed_on_and_leave_the_account_unsearched(hunter, client):
    account = live_account(client)
    for code, status in ((401, 409), (451, 409), (500, 502)):
        hunter.reply = httpx.Response(code, json={})
        assert find(client, account).status_code == status
    assert listed(client, account)["searched_at"] is None and not contact_routes.SEARCHING
    hunter.reply = None
    ok(find(client, account))


def test_a_workspace_makes_50_searches_a_day(hunter, client):
    account = live_account(client)
    store = client.app.state.workflow.store
    for _ in range(49):
        store.count_once_more("contacts:default", 50)
    ok(find(client, account))
    assert find(client, account, again=True).status_code == 429 and len(hunter.requests) == 1


@pytest.mark.parametrize("again", [False, True])
def test_two_searches_at_once_spend_once(hunter, client, again):
    account = live_account(client)
    started, release = threading.Event(), threading.Event()

    def wait():
        started.set()
        assert release.wait(10)

    hunter.during = wait
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(find, client, account, again)
        assert started.wait(10)
        second = find(client, account, again)
        release.set()
        assert first.result().status_code == 200
    assert second.status_code == 409 and len(hunter.requests) == 1


def test_an_account_deleted_during_a_search_stores_nothing(hunter, client):
    account = live_account(client)
    store = client.app.state.workflow.store

    def delete():
        with store.connect(write=True) as connection:
            connection.execute("DELETE FROM accounts WHERE id=?", (account,))

    hunter.during = delete
    assert find(client, account).status_code == 404 and store.contacts(account) == []


def test_only_one_contact_is_chosen_and_never_an_invalid_one(hunter, client):
    account = live_account(client)
    hunter.rows = [entry(), entry("ben@acme.example"), entry("bad@acme.example", verification={"status": "invalid"})]
    ana, ben, bad = [item["id"] for item in ok(find(client, account))["contacts"]]

    def chosen():
        return [item["id"] for item in listed(client, account)["contacts"] if item["chosen"]]

    assert ok(client.post(f"/api/contacts/{ana}/choose", json={"chosen": True}))["chosen"] is True
    ok(client.post(f"/api/contacts/{ben}/choose", json={"chosen": True}))
    assert chosen() == [ben]
    assert client.post(f"/api/contacts/{bad}/choose", json={"chosen": True}).status_code == 409 and chosen() == [ben]
    ok(client.post(f"/api/contacts/{ana}/choose", json={"chosen": False}))
    assert chosen() == [ben]
    ok(client.post(f"/api/contacts/{ben}/choose", json={"chosen": False}))
    assert chosen() == []


# ---- Do not contact ------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (" Ana@Acme.Example ", "ana@acme.example"), ("ACME.example", "acme.example"), ("www.acme.example", "acme.example"),
    ("bücher.example", "xn--bcher-kva.example"),
])
def test_values_have_one_spelling(value, expected):
    assert contacts.suppression_value(value) == expected


@pytest.mark.parametrize("value", ["com", "https://acme.example", "acme.example/x", "@acme.example", "a b@acme.example", "10.0.0.1", "a@b@c.example", "*.acme.example", "a..b"])
def test_other_values_are_refused(client, value):
    assert client.post("/api/do-not-contact", json={"value": value}).status_code == 422


def test_a_suppressed_domain_covers_its_subdomains_everywhere_in_the_workspace(hunter, client):
    first, second = live_account(client), live_account(client, name="Second")
    hunter.rows = [entry(), entry("ben@eu.acme.example"), entry("cy@notacme.example")]
    ok(find(client, first)), ok(find(client, second))
    other = make_workspace(client)["id"]
    ok(client.put(f"/api/workspaces/{other}/integrations", json={"hunter_key": "theirs"}))
    foreign = live_account(client, other)
    ok(find(client, foreign, headers=ws(other)))
    ok(client.post("/api/do-not-contact", json={"value": "EU.acme.example"}))
    for account in (first, second):
        assert [item["email"] for item in listed(client, account)["contacts"]] == ["ana.silva@acme.example"]
    assert len(listed(client, foreign, headers=ws(other))["contacts"]) == 2
    assert client.get("/api/do-not-contact", headers=ws(other)).json() == []
    ok(client.post("/api/do-not-contact", json={"value": "acme.example"}))
    answer = ok(find(client, first, again=True))
    assert answer["contacts"] == [] and "do-not-contact" in answer["reason"]
    assert [item["value"] for item in ok(client.get("/api/do-not-contact"))] == ["acme.example", "eu.acme.example"]
    assert client.request("DELETE", "/api/do-not-contact", json={"value": "Acme.example"}).status_code == 204
    assert client.request("DELETE", "/api/do-not-contact", json={"value": "acme.example"}).status_code == 404


def test_adding_the_same_value_twice_is_recorded_once(client):
    for _ in range(2):
        ok(client.post("/api/do-not-contact", json={"value": "acme.example"}))
    assert len(client.get("/api/do-not-contact").json()) == 1
    assert [item.action for item in client.app.state.workflow.store.events("default", area="contact")] == ["contact.suppressed"]


def test_someone_suppressed_during_a_search_is_not_stored(hunter, client):
    account = live_account(client)
    hunter.rows = [entry(), entry("ben@acme.example")]
    hunter.during = lambda: ok(client.post("/api/do-not-contact", json={"value": "ana.silva@acme.example"}))
    assert [item["email"] for item in ok(find(client, account))["contacts"]] == ["ben@acme.example"]


def test_deleting_with_never_keeps_the_person_away_and_out_of_the_audit_log(hunter, client):
    account = live_account(client)
    hunter.rows = [entry(), entry("ben@acme.example")]
    ana, ben = ok(find(client, account))["contacts"]
    ok(client.post(f"/api/contacts/{ben['id']}/choose", json={"chosen": True}))
    assert client.delete(f"/api/contacts/{ben['id']}").status_code == 204
    assert client.get("/api/do-not-contact").json() == []
    assert client.delete(f"/api/contacts/{ana['id']}?never=true").status_code == 204
    assert client.delete(f"/api/contacts/{ana['id']}").status_code == 404
    assert [item["value"] for item in client.get("/api/do-not-contact").json()] == ["ana.silva@acme.example"]
    assert [item["email"] for item in ok(find(client, account, again=True))["contacts"]] == ["ben@acme.example"]
    client.request("DELETE", "/api/do-not-contact", json={"value": "ana.silva@acme.example"})
    events = client.app.state.workflow.store.events("default", area="contact")
    assert {item.action for item in events} == {"contact.searched", "contact.chosen", "contact.deleted", "contact.allowed"}
    written = " ".join(item.model_dump_json() for item in events).casefold()
    assert "ana" not in written and "silva" not in written and "@" not in written


# ---- Who may do it -------------------------------------------------------------------------------

def test_another_workspace_sees_and_changes_nothing(hunter, client):
    account, other = live_account(client), ws(make_workspace(client)["id"])
    person = ok(find(client, account))["contacts"][0]["id"]
    assert client.get(f"/api/accounts/{account}/contacts", headers=other).status_code == 404
    assert find(client, account, again=True, headers=other).status_code == 404
    assert client.post(f"/api/contacts/{person}/choose", json={"chosen": True}, headers=other).status_code == 404
    assert client.delete(f"/api/contacts/{person}?never=true", headers=other).status_code == 404
    assert client.get("/api/do-not-contact", headers=other).json() == [] and len(hunter.requests) == 1
    assert [item["chosen"] for item in listed(client, account)["contacts"]] == [False]


def test_a_viewer_reads_but_cannot_change(hunter, team):
    owner = sign_in(OWNER)
    viewer = join(owner, "client@acme.example", "viewer")
    account = live_account(team)
    person = ok(find(owner, account))["contacts"][0]["id"]
    assert listed(viewer, account)["contacts"] and viewer.get("/api/do-not-contact").status_code == 200
    for response in (
        find(viewer, account, again=True), viewer.post(f"/api/contacts/{person}/choose", json={"chosen": True}),
        viewer.delete(f"/api/contacts/{person}"), viewer.post("/api/do-not-contact", json={"value": "acme.example"}),
        viewer.request("DELETE", "/api/do-not-contact", json={"value": "acme.example"}),
    ):
        assert response.status_code == 403
    assert len(hunter.requests) == 1


def test_sample_accounts_get_fictional_people_and_never_call_hunter(hunter, client):
    account = client.get("/api/accounts").json()[0]
    first = ok(find(client, account["id"]))
    assert first["provider"] == "sample" and first["linkedin_searches"] == [] and 1 <= len(first["contacts"]) <= 3
    for person in first["contacts"]:
        assert person["provider"] == "sample" and person["email"].endswith("@" + account["domain"])
        assert person["sources"] == [] and person["verification"] == "unknown" and person["role"] == person["title"]
    assert [item["id"] for item in ok(find(client, account["id"]))["contacts"]] == [item["id"] for item in first["contacts"]]
    invented = live_account(client, mode="demo", domain="real-company.com")
    assert find(client, invented).status_code == 409
    assert hunter.requests == []


def test_public_demo_has_only_simulated_contacts(hunter, tmp_path, monkeypatch):
    env(monkeypatch, tmp_path)
    from fastapi.testclient import TestClient
    from signalops.main import app

    with TestClient(app) as http:
        me = as_visitor("1.1.1.1")
        assert app.state.workflow.live.directory is None
        campaign = ok(http.post("/api/campaigns", json={"name": "Mine", "account_limit": 1}, headers=me))
        ok(http.post(f"/api/campaigns/{campaign['id']}/run", headers=me))
        sample = http.get("/api/accounts", params={"campaign_id": campaign["id"]}, headers=me).json()[0]["id"]
        person = ok(find(http, sample, headers=me))["contacts"][0]["id"]
        ok(http.post(f"/api/contacts/{person}/choose", json={"chosen": True}, headers=me))
        assert http.get(f"/api/accounts/{sample}/contacts", headers=as_visitor("2.2.2.2")).status_code == 404
        assert http.delete(f"/api/contacts/{person}?never=true", headers=me).status_code == 403
        assert len(listed(http, sample, headers=me)["contacts"]) >= 1
        assert http.delete(f"/api/contacts/{person}", headers=me).status_code == 204
        shared = next(item["id"] for item in http.get("/api/accounts", headers=me).json() if item["campaign_id"] != campaign["id"] and item["strongest_signal"])
        person = ok(find(http, shared, headers=me))["contacts"][0]["id"]
        assert http.post(f"/api/contacts/{person}/choose", json={"chosen": True}, headers=me).status_code == 403
        assert http.delete(f"/api/contacts/{person}", headers=me).status_code == 403
        real = live_account(http, campaign["workspace_id"])
        view = listed(http, real, headers=me)
        assert view["available"] is False and view["provider"] is None and "public demo" in view["reason"]
        assert find(http, real, headers=me).status_code == 403
        for response in (http.get("/api/do-not-contact", headers=me), http.post("/api/do-not-contact", json={"value": "a.example"}, headers=me),
                         http.request("DELETE", "/api/do-not-contact", json={"value": "a.example"}, headers=me)):
            assert response.status_code == 403
    assert hunter.requests == []


# ---- Integrations and export ---------------------------------------------------------------------

def test_the_key_belongs_to_one_workspace(hunter, client):
    resolve = client.app.state.integrations
    other = make_workspace(client)["id"]
    assert resolve.hunter("default").key == KEY and resolve.hunter(other) is None
    url = f"/api/workspaces/{other}/integrations"
    assert ok(client.get(url))["hunter"] == {"allowed": True, "configured": False, "source": None}
    assert ok(client.put(url, json={"hunter_key": " theirs "}))["hunter"] == {"allowed": True, "configured": True, "source": "workspace"}
    assert resolve.hunter(other).key == "theirs" and resolve.hunter(other) is resolve.hunter(other)
    assert resolve.status("default")["hunter"] == {"allowed": True, "configured": True, "source": "environment"}
    assert client.put(url, json={"hunter_key": "bad key\u00e9"}).status_code == 422
    assert ok(client.put(url, json={"hunter_key": ""}))["hunter"]["configured"] is False and resolve.hunter(other) is None
    assert [item.summary for item in client.app.state.workflow.store.events(other, area="integrations")] == ["Removed Hunter key", "Saved Hunter key"]


def rows_of(client, campaign):
    return list(csv.DictReader(io.StringIO(client.get(f"/api/export?format=sequencer&campaign_id={campaign}").text)))


@pytest.mark.parametrize("body, first_name, expected", [
    ("Hi team,\n\nHi team, again", "Ana", "Hi Ana,\n\nHi team, again"), ("Hello there,\nx", "Ana", "Hello Ana,\nx"),
    ("Hi Morgan,\nx", "Ana", "Hi Morgan,\nx"), ("Hi team,\nx", "", "Hi team,\nx"), ("Hi team,\nx", r"\1", "Hi \\1,\nx"),
])
def test_only_a_general_greeting_is_replaced(body, first_name, expected):
    from signalops.export import greet
    contact = Contact(id="c", account_id="a", email="ana@acme.example", first_name=first_name, found_at="2026-12-25", provider="sample")
    assert greet(body, contact) == expected and greet(body, None) == body


def test_the_chosen_contact_fills_the_sequencer_file_unless_suppressed(client):
    campaign = campaign_run(client)
    account = approvable(client, campaign)["id"]
    approve(client, account, "email")
    person = ok(find(client, account))["contacts"][0]
    before = rows_of(client, campaign)[0]
    assert before["email"] == "" and before["email_body"].startswith("Hi team,")  # Found, but nobody chose them.
    ok(client.post(f"/api/contacts/{person['id']}/choose", json={"chosen": True}))
    row = rows_of(client, campaign)[0]
    assert (row["email"], row["first_name"], row["last_name"]) == (person["email"], person["first_name"], person["last_name"])
    assert row["email_body"] == before["email_body"].replace("Hi team,", f"Hi {person['first_name']},", 1)
    store = client.app.state.workflow.store
    with store.connect(write=True) as connection:
        saved = store.read_contact(connection, person["id"]).model_copy(update={"first_name": "=1+1", "chosen": True})
        connection.execute("UPDATE contacts SET payload=? WHERE id=?", (saved.model_dump_json(), saved.id))
    assert rows_of(client, campaign)[0]["first_name"] == "'=1+1"
    with store.connect(write=True) as connection:  # On the list, with the contact somehow still stored.
        connection.execute("INSERT INTO do_not_contact VALUES ('default', ?, 'now')", (person["email"].split("@")[1],))
    row = rows_of(client, campaign)[0]
    assert row["email"] == row["first_name"] == row["last_name"] == ""


# ---- Finding companies ---------------------------------------------------------------------------

def campaign(**changes):
    return Campaign(**{"name": "Live", "id": "live", "created_at": "2026-12-07", "mode": "live", "industry": "Healthcare", "account_limit": 3, **changes})


def research(fake, tavily=None, hits=None):
    live = LiveResearch(tavily)
    live.directory = lambda workspace_id: fake.client() if workspace_id == "default" else None

    def search(*args, **kwargs):
        if isinstance(hits, Exception):
            raise hits
        return hits or []

    live.search_hits = search
    return live


NEWS = [providers.SearchHit("https://medco.example/a", "Medco launches AI agents", "Medco launched AI agents.")]
COMPANIES = [{"domain": "medco.example", "organization": "Medco"}, {"domain": "linkedin.com", "organization": "LinkedIn"},
             {"domain": "127.0.0.1", "organization": "x"}, {"domain": None}, "junk", {"domain": "care.example", "organization": "Care\x00 Co"},
             {"domain": "clinic.example", "organization": None}, {"domain": "fourth.example", "organization": "Fourth"}]


def test_discover_works_without_web_search():
    fake = FakeHunter()
    fake.companies = COMPANIES
    live = research(fake)
    found = live.discover(campaign(geography="Germany", company_size="51-200"))
    assert [(item.domain, item.name) for item in found] == [("medco.example", "Medco"), ("care.example", "Care Co"), ("clinic.example", "clinic.example")]
    assert {item.origin for item in found} == {"Hunter Discover"} and "No reason to write has been found yet" in found[0].reason
    body = json.loads(fake.requests[0].content)
    assert body["query"] == "Healthcare companies in Germany with company size 51-200" and body["limit"] >= 3
    assert str(fake.requests[0].url) == "https://api.hunter.io/v2/discover" and fake.requests[0].method == "POST"


def test_news_comes_first_and_discover_fills_the_places_left():
    fake = FakeHunter()
    fake.companies = COMPANIES
    found = research(fake, "key", NEWS).discover(campaign())
    assert [(item.domain, item.origin) for item in found] == [
        ("medco.example", "Public search result"), ("care.example", "Hunter Discover"), ("clinic.example", "Hunter Discover")]
    assert len(research(fake, "key", NEWS).discover(campaign(account_limit=1))) == 1 and len(fake.requests) == 1


def test_either_way_of_finding_companies_can_fail():
    fake = FakeHunter()
    fake.companies = COMPANIES
    for hits in ([], ProviderError("Search is down.")):
        assert len(research(fake, "key", hits).discover(campaign())) == 3
    fake.reply = httpx.Response(429, json={})
    assert [item.domain for item in research(fake, "key", NEWS).discover(campaign())] == ["medco.example"]
    with pytest.raises(ProviderError, match="no searches left"):
        research(fake).discover(campaign())
    fake.reply, fake.companies = None, []
    with pytest.raises(ProviderError, match="No companies matched"):
        research(fake).discover(campaign())


def test_discover_is_not_asked_without_filters_or_with_a_list():
    fake = FakeHunter()
    live = research(fake)
    with pytest.raises(ProviderError, match="Choose an industry"):
        live.discover(campaign(industry="Any industry"))
    assert [item.domain for item in research(fake, "key", NEWS).discover(campaign(industry="All industries"))] == ["medco.example"]
    assert [item.domain for item in live.discover(campaign(urls=["https://mine.example/"]))] == ["mine.example"]
    with pytest.raises(ProviderError, match="TAVILY_API_KEY"):
        live.discover(campaign(companies=["Acme Corp"]))  # A name needs web search to find its site.
    with pytest.raises(ProviderError, match="TAVILY_API_KEY"):
        live.discover(campaign(workspace_id="other"))
    assert fake.requests == []


def test_a_campaign_can_be_made_from_filters_with_only_a_hunter_key(hunter, client, monkeypatch):
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], []))
    hunter.companies = COMPANIES
    payload = {"name": "Filters", "mode": "live", "industry": "Healthcare", "account_limit": 2}
    created = ok(client.post("/api/campaigns", json=payload))
    ok(client.post(f"/api/campaigns/{created['id']}/run"))
    accounts = client.get("/api/accounts", params={"campaign_id": created["id"]}).json()
    assert {item["domain"] for item in accounts} == {"medco.example", "care.example"}
    assert [request.url.path for request in hunter.requests] == ["/v2/discover"]  # A run never searches for people.
    other = make_workspace(client)["id"]
    assert client.post("/api/campaigns", json=payload, headers=ws(other)).status_code == 422
