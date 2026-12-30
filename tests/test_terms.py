"""Before a company can be a customer: accepted terms, a private address to write to, and no Hunter."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from signalops import main
from signalops.terms import Terms
from tests.people import DETAILS, ORIGIN, OWNER, mail_to, person, register, service_env, sign_in, token_in
from tests.test_companies import companies, home

ANA = "ana@acme.example"
TEXT = "Version: 2027-01\n# Who we are\n\nThe <b>company</b> & you.\nSecond line.\n\n- One\n- Two\n"


@pytest.fixture
def terms(tmp_path, monkeypatch):
    path = tmp_path / "terms.txt"
    path.write_text(TEXT, encoding="utf-8")
    service_env(monkeypatch, tmp_path, SIGNALOPS_TERMS_FILE=str(path), SIGNALOPS_SUPPORT_EMAIL="help@agency.example")
    with TestClient(main.app, base_url=ORIGIN) as client:
        yield client


def asks(client, **changes):
    return client.post("/api/auth/register", json=DETAILS | {"company": "Acme", "website": "acme.example", "email": ANA} | changes)


def test_the_page_shows_the_text_and_never_its_markup(terms):
    page = terms.get("/terms").text
    assert "<h2>Who we are</h2>" in page and "<p>The &lt;b&gt;company&lt;/b&gt; &amp; you. Second line.</p>" in page
    assert "<ul><li>One</li><li>Two</li></ul>" in page and "2027-01" in page
    assert terms.get("/api/session").json()["terms"] == "2027-01"
    assert 'href="/terms"' in terms.get("/").text


@pytest.mark.parametrize("accepted", ["", "2026-01"])
def test_a_company_has_to_accept_the_current_terms(terms, accepted):
    refused = asks(terms, terms=accepted)
    assert refused.status_code == 422 and "accept the terms" in refused.json()["detail"].lower()
    assert mail_to(ANA) == []


def test_who_accepted_what_and_when_is_kept(terms):
    ana = register(ANA, terms="2027-01")
    operator = sign_in(OWNER)
    found = operator.get(f"/api/operator/companies/{companies(operator)['Acme']['id']}").json()
    assert found["terms_version"] == "2027-01" and found["terms_accepted_at"]
    own = ana.get(f"/api/workspaces/{home(ana)['id']}/company").json()
    assert (own["terms_version"], own["terms_accepted_at"]) == ("2027-01", found["terms_accepted_at"])
    download = ana.get(f"/api/workspaces/{home(ana)['id']}/download").json()
    assert download["terms_accepted"][0]["terms_version"] == "2027-01"
    assert ana.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204
    with main.app.state.workflow.store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM terms_accepted").fetchone()[0] == 0


def test_a_registration_from_before_the_terms_records_none(service, monkeypatch):
    client = person()
    assert asks(client).status_code == 202
    with main.app.state.workflow.store.connect() as connection:  # The release before this one can still read it.
        assert "terms" not in json.loads(connection.execute("SELECT payload FROM registrations").fetchone()[0])
    client.post("/api/auth/verify", json={"token": token_in(mail_to(ANA)[-1])})
    operator = sign_in(OWNER)
    found = operator.get(f"/api/operator/companies/{companies(operator)['Acme']['id']}").json()
    assert (found["terms_version"], found["terms_accepted_at"]) == ("", None)


def test_without_terms_there_is_no_page_and_no_link(service):
    assert service.get("/terms").status_code == 404
    assert "/terms" not in service.get("/").text and service.get("/api/session").json()["terms"] == ""


@pytest.mark.parametrize("text", ["No version\nText", "Version: 1\n", "Version: <b>\nText", None])
def test_a_file_that_cannot_be_used_stops_the_start(monkeypatch, tmp_path, text):
    path = tmp_path / "terms.txt"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("SIGNALOPS_TERMS_FILE", str(path))
    with pytest.raises(RuntimeError, match="SIGNALOPS_TERMS_FILE"):
        Terms.from_env()


# ---- A private address ---------------------------------------------------------------------------

def test_the_trust_pages_name_the_private_address(terms):
    for path in ("/privacy", "/security"):
        page = terms.get(path).text
        assert 'href="mailto:help@agency.example"' in page and "github.com/sabarishraja/signalops-ai/issues" not in page
        assert "<!--" not in page and "{support}" not in page


@pytest.mark.parametrize("address", ["", 'x"><script>@a.example'])
def test_without_a_good_address_they_keep_the_public_one(monkeypatch, tmp_path, address):
    service_env(monkeypatch, tmp_path, SIGNALOPS_SUPPORT_EMAIL=address)
    if address:
        with pytest.raises(RuntimeError, match="SIGNALOPS_SUPPORT_EMAIL"), TestClient(main.app, base_url=ORIGIN):
            pass
        return
    with TestClient(main.app, base_url=ORIGIN) as client:
        for path in ("/privacy", "/security"):
            page = client.get(path).text
            assert "github.com/sabarishraja/signalops-ai/issues" in page and "mailto:" not in page and "<!--" not in page


def test_the_demo_can_name_one_too(monkeypatch, make_client):
    monkeypatch.setenv("SIGNALOPS_SUPPORT_EMAIL", "help@agency.example")
    http, _ = make_client(public_mode=True)
    with http:
        assert 'href="mailto:help@agency.example"' in http.get("/privacy").text


# ---- Hunter --------------------------------------------------------------------------------------

@pytest.mark.parametrize("allowed", ["", "1"])
def test_hunter_is_off_for_companies_until_it_is_allowed(monkeypatch, tmp_path, allowed):
    from cryptography.fernet import Fernet

    service_env(monkeypatch, tmp_path, SIGNALOPS_SECRET_KEY=Fernet.generate_key().decode(), SIGNALOPS_HUNTER="1")
    with TestClient(main.app, base_url=ORIGIN):
        ana = register(ANA)
        place = f"/api/workspaces/{home(ana)['id']}/integrations"
        assert ana.put(place, json={"hunter_key": "abc"}).status_code == 200
        cookies = ana.cookies
    monkeypatch.setenv("SIGNALOPS_HUNTER", allowed)
    with TestClient(main.app, base_url=ORIGIN, cookies=cookies) as ana:
        state = ana.get(place).json()["hunter"]
        assert state["allowed"] is bool(allowed) and state["configured"] is bool(allowed)
        assert bool(main.app.state.integrations.hunter(home(ana)["id"])) is bool(allowed)
        saved = ana.put(place, json={"hunter_key": "new"})
        assert saved.status_code == (200 if allowed else 422)
        assert ana.put(place, json={"hunter_key": ""}).status_code == 200  # Taking one away always works.


def test_hunter_stays_on_where_people_run_their_own_server(client):
    assert client.get("/api/settings").json()["hunter"]["allowed"] is True


def test_every_page_template_is_filled(terms):
    for path in ("/", "/privacy", "/security", "/terms"):
        assert not re.search(r"<!--/?(demo|service|private|public|terms)-->|\{\w+\}", terms.get(path).text), path
