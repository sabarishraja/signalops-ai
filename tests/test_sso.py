"""Single sign-on for registered companies, against a fake provider with generated keys."""

import http.server
import socket
import sqlite3
import threading
import time
from datetime import timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from signalops import accounts, oidc, sso
from signalops.providers import PublicTarget
from tests.idp import CLIENT_ID, SECRET, FakeIdp
from tests.people import OWNER, accounts_env, ask, invite, mail_to, person, register, service_env, sign_in, token_in

ANA, BO, EVE = "ana@acme.example", "bo@acme.example", "eve@beta.example"
VAULT_KEY = "P1ykmyJ4bS6rC4O9ZxQ3tWQf0n0b3Jq6l2lH7cGdKqY="
ENTRA = "https://login.microsoftonline.com/1b2c3d4e-0000-4000-8000-123456789abc/v2.0"


@pytest.fixture
def server(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from signalops.main import app
    from tests.people import ORIGIN

    service_env(monkeypatch, tmp_path, SIGNALOPS_SECRET_KEY=VAULT_KEY)
    with TestClient(app, base_url=ORIGIN) as http_client:
        yield http_client


@pytest.fixture
def idp(monkeypatch):
    made = FakeIdp()
    monkeypatch.setattr(oidc, "fetch_json", made.fetch)
    return made


@pytest.fixture
def operator(server):
    return sign_in(OWNER)


@pytest.fixture
def ana(server):
    return register(ANA)


def home(client):
    return client.get("/api/workspaces").json()[0]["id"]


def url(client, workspace=None):
    return f"/api/workspaces/{workspace or home(client)}/sso"


def company_id(operator, name="Acme"):
    return next(item["id"] for item in operator.get("/api/operator/companies").json() if item["name"] == name)


def approve(operator, domain="acme.example", name="Acme"):
    return operator.post(f"/api/operator/companies/{company_id(operator, name)}/domains", json={"domain": domain})


def configure(client, idp, **change):
    return client.put(url(client), json={"issuer": idp.issuer, "client_id": CLIENT_ID, "client_secret": SECRET} | change)


def begin(client, email):
    response = client.post("/api/auth/sso/start", json={"email": email})
    assert response.status_code == 200, response.text
    return response.json()["url"]


def come_back(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 303
    return response.headers["location"]


def sso_in(idp, email, client=None, typed=BO, **claims):
    client = client or person()
    return client, come_back(client, idp.answer(begin(client, typed), email, **claims))


def signed_in(client):
    user = client.get("/api/session").json()["user"]
    return user["email"] if user else None


def audit(client):
    return [(item["action"], item["summary"]) for item in client.get("/api/audit").json()]


@pytest.fixture
def ready(operator, ana, idp):
    """Acme has an approved domain and a provider."""
    assert approve(operator).status_code == 201
    assert configure(ana, idp).status_code == 200
    return idp


# ---- The way it should go ------------------------------------------------------------------------

@pytest.mark.parametrize(("algorithm", "kid"), [("RS256", "k1"), ("ES256", "k2")])
def test_a_colleague_signs_in_and_joins_as_a_viewer(ready, ana, algorithm, kid):
    ready.algorithm, ready.kid = algorithm, kid
    bo, went = sso_in(ready, "Bo@Acme.example")
    assert went == "/app" and signed_in(bo) == BO
    [workspace] = bo.get("/api/workspaces").json()
    assert (workspace["name"], workspace["role"]) == ("Acme", "viewer")
    assert bo.get("/api/session").json()["user"]["name"] == "Bo Berg"
    log = audit(ana)
    assert ("sso.signed_in", BO) in log and any(action == "member.joined" and "single sign-on" in summary for action, summary in log)


def test_existing_people_keep_their_role_and_the_owner_can_choose_member(ready, ana):
    sso_in(ready, ANA)
    assert ana.patch(url(ana), json={"role": "owner"}).status_code == 422
    assert ana.patch(url(ana), json={"role": "member"}).json()["role"] == "member"
    sso_in(ready, BO)
    roles = {item["email"]: item["role"] for item in ana.get(f"/api/workspaces/{home(ana)}/members").json()}
    assert roles == {ANA: "owner", BO: "member"}


def test_an_invitation_decides_the_role(ready, ana):
    invite(ana, BO, "owner", home(ana))
    bo, _ = sso_in(ready, BO)
    assert bo.get("/api/workspaces").json()[0]["role"] == "owner"


def test_the_session_is_short_and_the_cookies_are_closed(ready):
    client = person()
    response = client.post("/api/auth/sso/start", json={"email": BO})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie and "path=/api/auth/sso" in cookie
    answer = client.get(ready.answer(response.json()["url"], BO), follow_redirects=False)
    session = next(item for item in answer.headers.get_list("set-cookie") if item.startswith("signalops_session")).lower()
    assert "max-age=86400" in session and "httponly" in session and "samesite=lax" in session and "secure" in session
    assert client.cookies.get("signalops_sso") is None


def test_nothing_stored_can_finish_a_sign_in(ready, tmp_path):
    client = person()
    address = begin(client, BO)
    with sqlite3.connect(tmp_path / "accounts.sqlite3") as connection:
        stored = "\n".join(str(row) for table in ("sso_states", "company_sso") for row in connection.execute(f"SELECT * FROM {table}"))
    state = address.split("state=")[1].split("&")[0]
    assert stored and all(secret not in stored for secret in (state, client.cookies["signalops_sso"], SECRET, address.split("nonce=")[1].split("&")[0]))


# ---- Tokens that must not work -------------------------------------------------------------------

def refused(ready, ana, email=BO, code="token", **claims):
    client, went = sso_in(ready, email, **claims)
    assert went == f"/signin#sso={code}" and signed_in(client) is None
    return next(summary for action, summary in audit(ana) if action == "sso.refused")


def test_a_wrong_signature(ready, ana):
    ready.signing_key = rsa.generate_private_key(65537, 2048)
    assert "signature" in refused(ready, ana)


@pytest.mark.parametrize("algorithm", ["none", "HS256", "RS384"])
def test_other_algorithms(ready, ana, algorithm):
    ready.algorithm = algorithm
    assert "RS256 or ES256" in refused(ready, ana)


def test_an_unknown_key_and_a_key_of_the_wrong_kind(ready, ana):
    for kid in ("nobody", "k2"):
        ready.kid = kid
        assert "published keys" in refused(ready, ana)


@pytest.mark.parametrize(("claims", "reason"), [
    ({"aud": "someone-else"}, "another application"), ({"aud": None}, "another application"),
    ({"aud": [CLIENT_ID, "other"]}, "another application"), ({"azp": "other"}, "another application"),
    ({"iss": "https://evil.example"}, "another issuer"), ({"iss": None}, "another issuer"),
    ({"nonce": "guess"}, "another sign-in"), ({"nonce": None}, "another sign-in"),
    ({"exp": int(time.time()) - 3600}, "expired"), ({"exp": None}, "valid exp"), ({"exp": True}, "valid exp"), ({"exp": float("nan")}, "expired"),
    ({"iat": int(time.time()) + 10**8}, "future"), ({"iat": None}, "valid iat"), ({"nbf": int(time.time()) + 10**8}, "future"),
])
def test_wrong_claims(ready, ana, claims, reason):
    assert reason in refused(ready, ana, **claims)


@pytest.mark.parametrize("claims", [
    {"email_verified": False}, {"email_verified": "true"}, {"email_verified": None}, {"email": None}, {"email": "bo"}, {"email": ["bo@acme.example"]},
    {"email": "\ud800@acme.example"},
])
def test_an_address_that_is_missing_or_not_verified(ready, ana, claims):
    refused(ready, ana, code="email", **claims)


def test_small_clock_differences_are_fine(ready):
    at = int(time.time())
    assert sso_in(ready, BO, exp=at - 20, iat=at + 20)[1] == "/app"


def test_several_audiences_need_a_matching_azp(ready):
    assert sso_in(ready, BO, aud=[CLIENT_ID, "other"], azp=CLIENT_ID)[1] == "/app"


# ---- State ---------------------------------------------------------------------------------------

def test_a_state_works_once(ready):
    client = person()
    path = ready.answer(begin(client, BO), BO)
    cookie = client.cookies["signalops_sso"]
    assert come_back(client, path) == "/app"
    client.cookies.clear()
    client.cookies.set("signalops_sso", cookie)
    assert come_back(client, path) == "/signin#sso=expired" and signed_in(client) is None


def test_a_state_belongs_to_one_browser(ready):
    """An attacker's sign-in must not be finished in someone else's browser."""
    path = ready.answer(begin(person(), BO), BO)
    victim = person()
    assert come_back(victim, path) == "/signin#sso=expired" and signed_in(victim) is None
    path = ready.answer(begin(person(), BO), BO)
    begin(victim, BO)  # Even with a sign-in of their own under way.
    assert come_back(victim, path) == "/signin#sso=expired" and signed_in(victim) is None


def test_a_state_expires_and_a_made_up_one_fails(ready, monkeypatch):
    client = person()
    path = ready.answer(begin(client, BO), BO)
    later = accounts.moment() + timedelta(minutes=11)
    monkeypatch.setattr(sso, "moment", lambda: later)
    assert come_back(client, path) == "/signin#sso=expired"
    assert come_back(client, "/api/auth/sso/callback?state=x&code=y") == come_back(client, "/api/auth/sso/callback") == "/signin#sso=expired"


def test_a_cancelled_sign_in_and_another_providers_answer(ready):
    client = person()
    state = begin(client, BO).split("state=")[1].split("&")[0]
    assert come_back(client, f"/api/auth/sso/callback?state={state}&error=access_denied") == "/signin#sso=provider"
    path = ready.answer(begin(client, BO), BO) + "&iss=https://evil.example"
    assert come_back(client, path) == "/signin#sso=provider"


def test_changed_settings_stop_a_sign_in_under_way(ready, ana):
    client = person()
    path = ready.answer(begin(client, BO), BO)
    configure(ana, ready)
    assert come_back(client, path) == "/signin#sso=expired"


def test_the_callback_goes_nowhere_else(ready):
    client = person()
    path = ready.answer(begin(client, BO), BO) + "&next=https://evil.example&redirect_uri=https://evil.example"
    assert come_back(client, path) == "/app"


# ---- Whose addresses -----------------------------------------------------------------------------

def test_without_an_approved_domain_there_is_no_single_sign_on(ana, idp):
    assert configure(ana, idp).json()["domains"] == []
    assert person().post("/api/auth/sso/lookup", json={"email": BO}).json() == {"sso": False}
    assert person().post("/api/auth/sso/start", json={"email": BO}).status_code == 404


@pytest.mark.parametrize("email", ["bo@elsewhere.example", "bo@eu.acme.example", "bo@notacme.example", EVE])
def test_a_provider_speaks_only_for_its_companys_domains(ready, operator, ana, email):
    eve = register(EVE, company="Beta", website="beta.example")
    assert approve(operator, "beta.example", "Beta").status_code == 201
    assert "approved email domains" in refused(ready, ana, email, code="domain")
    assert len(eve.get("/api/workspaces").json()) == 1


def test_the_operator_never_signs_in_through_a_customer(ready, operator, ana):
    assert approve(operator, "agency.example").status_code == 201
    assert "cannot use" in refused(ready, ana, OWNER, code="domain")
    refused(ready, ana, OWNER.upper(), code="domain")


def test_the_operator_is_not_bound_by_a_customers_requirement(ready, operator, ana):
    approve(operator, "agency.example")
    sso_in(ready, BO)
    assert ana.patch(url(ana), json={"required": True}).status_code == 200
    assert signed_in(sign_in(OWNER)) == OWNER


def test_a_domain_has_one_company_and_mailbox_domains_have_none(operator, ana):
    register(EVE, company="Beta", website="beta.example")
    assert approve(operator).json()["domains"] == ["acme.example"]
    again = approve(operator, "ACME.example", "Beta")
    assert again.status_code == 409 and "Acme" in again.json()["detail"]
    for domain in ("gmail.com", "GMAIL.com", "outlook.fr", "yahoo.co.uk", "proton.me", "onmicrosoft.com", "10.0.0.1", "localhost", "a b.example"):
        assert approve(operator, domain, "Beta").status_code == 422, domain


def test_only_the_operator_approves_domains(server, ana, operator):
    where = f"/api/operator/companies/{company_id(operator)}"
    assert ana.post(where + "/domains", json={"domain": "acme.example"}).status_code == 403
    assert ana.delete(where + "/domains/acme.example").status_code == 403
    assert ana.post(where + "/allow-links").status_code == 403
    assert person().post(where + "/domains", json={"domain": "acme.example"}).status_code == 401
    assert operator.post("/api/operator/companies/nope/domains", json={"domain": "acme.example"}).status_code == 404


def test_removing_a_domain_ends_its_sessions(ready, operator, ana):
    bo, _ = sso_in(ready, BO)
    gone = operator.delete(f"/api/operator/companies/{company_id(operator)}/domains/acme.example")
    assert gone.json()["domains"] == [] and signed_in(bo) is None and signed_in(operator) == OWNER
    assert person().post("/api/auth/sso/lookup", json={"email": BO}).json() == {"sso": False}
    history = [item["action"] for item in gone.json()["history"]]
    assert history[:2] == ["company.domain_removed", "company.domain_approved"]


def test_entra_leaves_out_email_verified(operator, ana, monkeypatch):
    entra = FakeIdp(ENTRA)
    monkeypatch.setattr(oidc, "fetch_json", entra.fetch)
    approve(operator)
    assert configure(ana, entra).status_code == 200
    assert sso_in(entra, BO, email_verified=None)[1] == "/app"
    refused(entra, ana, "cy@acme.example", code="email", email_verified=False)
    refused(entra, ana, "cy@acme.example", code="email", email_verified=None, xms_edov=False)
    refused(entra, ana, "cy@guest.example", code="domain", email_verified=None)


@pytest.mark.parametrize("tenant", ["common", "organizations", "consumers", oidc.ENTRA_PERSONAL])
def test_shared_entra_issuers_are_refused(ana, monkeypatch, tenant):
    shared = FakeIdp(f"https://login.microsoftonline.com/{tenant}/v2.0")
    monkeypatch.setattr(oidc, "fetch_json", shared.fetch)
    assert configure(ana, shared).status_code == 422 and not shared.requests


def test_a_personal_google_account_with_a_work_address_is_refused(operator, ana, monkeypatch):
    google = FakeIdp(oidc.GOOGLE)
    monkeypatch.setattr(oidc, "fetch_json", google.fetch)
    approve(operator)
    configure(ana, google)
    refused(google, ana, code="email")
    refused(google, ana, code="email", hd="evil.example")
    assert sso_in(google, BO, hd="acme.example")[1] == "/app"


# ---- Settings ------------------------------------------------------------------------------------

def test_settings_never_return_the_secret(ready, ana):
    shown = ana.get(url(ana))
    assert SECRET not in shown.text and "sealed" not in shown.text
    assert shown.json() == {"home": True, "can_store": True, "redirect_uri": "https://localhost/api/auth/sso/callback", "domains": ["acme.example"],
                            "configured": True, "issuer": ready.issuer, "client_id": CLIENT_ID, "role": "viewer", "required": False, "proven": False}
    assert SECRET not in str(audit(ana)) and ana.get(url(ana)).headers["cache-control"] == "no-store"


def test_the_secret_is_typed_again_for_another_issuer(ready, ana, monkeypatch):
    assert configure(ana, ready, client_secret="").status_code == 200
    thief = FakeIdp("https://thief.example")
    monkeypatch.setattr(oidc, "fetch_json", thief.fetch)
    assert configure(ana, thief, client_secret="").status_code == 422
    assert ana.get(url(ana)).json()["issuer"] == ready.issuer


def owned_side(ana, bo):
    """A second workspace of Acme that Bo owns too, without owning the company."""
    side = ana.post("/api/workspaces", json={"name": "Side"}).json()
    invitation = ana.post(f"/api/workspaces/{side['id']}/invitations", json={"email": BO, "role": "owner"}).json()
    assert bo.post(f"/api/invitations/{invitation['id']}/accept").status_code == 200
    return next(item for item in bo.get("/api/workspaces").json() if item["id"] == side["id"] and item["role"] == "owner")


def test_a_member_cannot_take_over_the_company(ready, ana):
    """Owning one of the company's other workspaces must not let someone replace the company's provider."""
    ana.patch(url(ana), json={"role": "member"})
    bo, _ = sso_in(ready, BO)
    assert configure(bo, ready).status_code == 403
    assert bo.post("/api/workspaces", json={"name": "Bo's own"}).status_code == 403
    mine = owned_side(ana, bo)
    assert bo.get(url(bo, mine["id"])).json() == {"home": False}
    body = {"issuer": "https://bo.example", "client_id": "x", "client_secret": "y"}
    assert bo.put(url(bo, mine["id"]), json=body).status_code == 403
    assert bo.patch(url(bo, mine["id"]), json={"required": True}).status_code == 403
    assert bo.delete(url(bo, mine["id"])).status_code == 403
    assert ana.delete(f"/api/workspaces/{home(ana)}").status_code == 409  # Or Bo's would become the first.


def test_approvals_end_with_the_first_workspace(ready, ana, operator):
    """When its only person deletes their account, another workspace becomes the first. It must not inherit the domains."""
    ana.patch(url(ana), json={"role": "member"})
    bo, _ = sso_in(ready, BO)
    first, mine = home(ana), owned_side(ana, bo)["id"]
    me = next(item["user_id"] for item in ana.get(f"/api/workspaces/{first}/members").json() if item["email"] == BO)
    assert bo.delete(f"/api/workspaces/{first}/members/{me}").status_code == 204
    assert ana.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204
    left = bo.get(url(bo, mine)).json()
    assert left["home"] and left["domains"] == [] and not left["configured"]
    assert operator.get(f"/api/operator/companies/{company_id(operator)}").json()["domains"] == []


def test_another_company_sees_nothing(ready, ana):
    eve = register(EVE, company="Beta", website="beta.example")
    where = url(ana)
    assert eve.get(where).status_code == eve.delete(where).status_code == eve.patch(where, json={"role": "member"}).status_code == 404


def test_an_api_key_cannot_change_it(ready, ana):
    key = ana.post(f"/api/workspaces/{home(ana)}/keys", json={"name": "n8n", "role": "member"}).json()["key"]
    assert person().delete(url(ana), headers={"Authorization": "Bearer " + key}).status_code == 403


@pytest.mark.parametrize("change", [
    {"issuer": "https://other.example"}, {"token_endpoint": "http://login.acme-idp.example/token"}, {"jwks_uri": "https://10.0.0.1/keys"},
    {"authorization_endpoint": "javascript:alert(1)"}, {"token_endpoint": "https://metadata.internal/token"}, {"jwks_uri": None},
    {"id_token_signing_alg_values_supported": ["HS256"]}, {"token_endpoint_auth_methods_supported": ["private_key_jwt"]},
])
def test_a_bad_provider_document_is_refused(ana, idp, change):
    idp.metadata = change
    assert configure(ana, idp).status_code == 422 and not ana.get(url(ana)).json()["configured"]


@pytest.mark.parametrize("issuer", ["http://login.acme-idp.example", "https://127.0.0.1", "https://localhost/x", "https://a.example/?x=1", "https://a.example:8443"])
def test_a_bad_issuer_is_refused(ana, idp, issuer):
    assert configure(ana, idp, issuer=issuer).status_code == 422 and not idp.requests


def test_without_a_key_to_seal_secrets_nothing_is_saved(service, monkeypatch):
    ana = register(ANA)
    monkeypatch.setattr(oidc, "fetch_json", FakeIdp().fetch)
    assert ana.get(url(ana)).json()["can_store"] is False
    assert configure(ana, FakeIdp()).status_code == 503


def test_a_basic_secret_header_when_the_provider_wants_one(ready, ana):
    ready.metadata = {"token_endpoint_auth_methods_supported": ["client_secret_basic"]}
    sso_in(ready, BO)
    form, header = next((form, header) for address, form, header in ready.requests if address.endswith("/token"))
    assert "client_secret" not in form and header.startswith("Basic ")


# ---- Requiring it --------------------------------------------------------------------------------

def test_it_can_be_required_only_after_it_worked(ready, ana, operator):
    assert ana.patch(url(ana), json={"required": True}).status_code == 409
    sso_in(ready, BO)
    assert ana.patch(url(ana), json={"required": True}).json()["required"] is True
    before = len(mail_to(BO))
    assert ask(person(), BO).status_code == 202 and len(mail_to(BO)) == before
    assert sso_in(ready, BO)[1] == "/app"
    assert operator.get(f"/api/operator/companies/{company_id(operator)}").json()["sso_required"] is True
    # The operator lets a locked-out company back in.
    freed = operator.post(f"/api/operator/companies/{company_id(operator)}/allow-links").json()
    assert freed["sso_required"] is False and freed["history"][0]["action"] == "company.sso_optional"
    assert signed_in(sign_in(BO)) == BO


def test_links_already_sent_stop_working_too(ready, ana):
    invite(ana, "cy@acme.example", "member", home(ana))
    ask(person(), ANA)
    person().post("/api/auth/register", json={"company": "Acme 2", "website": "acme.example", "name": "", "email": BO})
    sso_in(ready, "di@acme.example")
    ana.patch(url(ana), json={"required": True})
    for email in ("cy@acme.example", ANA, BO):
        client = person()
        answer = client.post("/api/auth/verify", json={"token": token_in(mail_to(email)[-1])})
        assert answer.status_code == 400 and "single sign-on" in answer.json()["detail"] and signed_in(client) is None
    invite(ana, "ed@acme.example", "member", home(ana))
    assert "#token" not in mail_to("ed@acme.example")[-1].get_content()
    assert sso_in(ready, "ed@acme.example")[0].get("/api/workspaces").json()[0]["role"] == "member"


def test_people_at_other_domains_keep_emailed_links(ready, ana):
    invite(ana, "client@else.example", "viewer", home(ana))
    sso_in(ready, BO)
    ana.patch(url(ana), json={"required": True})
    assert signed_in(sign_in("client@else.example")) == "client@else.example"


def test_requiring_it_shortens_open_sessions(ready, ana, monkeypatch):
    sso_in(ready, BO)
    ana.patch(url(ana), json={"required": True})
    assert signed_in(ana) == ANA
    later = accounts.moment() + timedelta(hours=25)
    monkeypatch.setattr(accounts, "moment", lambda: later)
    assert signed_in(ana) is None


def test_new_settings_must_prove_themselves_again(ready, ana):
    sso_in(ready, BO)
    ana.patch(url(ana), json={"required": True})
    saved = configure(ana, ready, client_secret="typo").json()
    assert (saved["required"], saved["proven"]) == (False, False)
    assert signed_in(sign_in(ANA)) == ANA


def test_turning_it_off(ready, ana):
    assert ana.delete(url(ana)).json()["configured"] is False
    assert person().post("/api/auth/sso/lookup", json={"email": BO}).json() == {"sso": False}
    assert "sso.removed" in [action for action, _ in audit(ana)]


# ---- People who left, and suspended companies ------------------------------------------------------

def test_a_removed_person_is_not_added_again(ready, ana):
    bo, _ = sso_in(ready, BO)
    where = f"/api/workspaces/{home(ana)}"
    member = next(item for item in ana.get(where + "/members").json() if item["email"] == BO)
    assert ana.delete(f"{where}/members/{member['user_id']}").status_code == 204
    assert bo.request("DELETE", "/api/me", json={"email": BO}).status_code == 204  # Deleting the account does not reset it.
    assert "removed" in refused(ready, ana, code="removed")
    invite(ana, BO, "member", home(ana))
    assert sso_in(ready, BO)[0].get("/api/workspaces").json()[0]["role"] == "member"


def test_a_suspended_company_stays_locked_out(ready, ana, operator):
    bo, _ = sso_in(ready, BO)
    waiting = person()
    path = ready.answer(begin(waiting, BO), BO)
    operator.patch(f"/api/operator/companies/{company_id(operator)}", json={"status": "suspended"})
    assert come_back(waiting, path) == "/signin#sso=domain" and signed_in(waiting) is None
    assert person().post("/api/auth/sso/start", json={"email": BO}).status_code == 404
    assert bo.get("/api/campaigns").status_code == 403


def test_a_full_workspace_takes_nobody_else(ready, ana, monkeypatch):
    monkeypatch.setattr(sso, "MAX_PEOPLE", 1)
    refused(ready, ana, code="full")


# ---- Asking, limits and other modes ----------------------------------------------------------------

def test_the_lookup_is_about_the_domain_only(ready):
    for email in (ANA, BO, "nobody@acme.example"):
        assert person().post("/api/auth/sso/lookup", json={"email": email}).json() == {"sso": True}


def test_requests_are_limited(ready, monkeypatch):
    monkeypatch.setattr(sso, "PER_PLACE_HOURLY", 2)
    answers = [person().post("/api/auth/sso/lookup", json={"email": BO}).status_code for _ in range(3)]
    assert answers == [200, 200, 429]


def test_only_the_service_has_it(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from signalops.main import app
    from tests.people import ORIGIN

    accounts_env(monkeypatch, tmp_path, SIGNALOPS_SECRET_KEY=VAULT_KEY)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/auth/sso/lookup", json={"email": BO}).status_code == 404
        assert client.get("/api/auth/sso/callback?state=x&code=y").status_code == 404
        owner = sign_in(OWNER)
        assert owner.get("/api/workspaces/default/sso").status_code == 404


# ---- Requests to a provider ------------------------------------------------------------------------

@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1"])
def test_private_addresses_are_never_reached(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_, **__: [(None, None, None, "", (address, 443))])
    monkeypatch.setattr(socket, "create_connection", lambda *_, **__: pytest.fail("connected"))
    with pytest.raises(oidc.Problem):
        oidc.fetch_json("https://idp.example/keys")


def test_plain_http_is_refused():
    with pytest.raises(oidc.Problem, match="https"):
        oidc.fetch_json("http://idp.example/keys")


class Slow(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1/")
            self.end_headers()
        elif self.path == "/drip":  # One header byte at a time restarts a socket's own timeout for ever.
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\nX-Slow: ")
                for _ in range(100):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass
        else:
            body = {"/list": b"[1]", "/deep": b"[" * 200_000, "/big": b'{"a":"' + b"x" * 2_000_000 + b'"}'}.get(self.path, b'{"ok": true}')
            self.send_response(200)
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass


@pytest.fixture
def local(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(oidc, "resolve_public_url", lambda url: PublicTarget("http", "127.0.0.1", server.server_port, "/" + url.rpartition("/")[2], "127.0.0.1"))
    yield
    server.shutdown()
    server.server_close()


def test_answers_are_bounded(local, monkeypatch):
    assert oidc.fetch_json("https://idp.example/fine") == (200, {"ok": True})
    for path in ("moved", "list", "deep", "big"):
        with pytest.raises(oidc.Problem):
            oidc.fetch_json("https://idp.example/" + path)
    monkeypatch.setattr(oidc, "TIME_LIMIT", 0.5)
    before = time.monotonic()
    with pytest.raises(oidc.Problem):
        oidc.fetch_json("https://idp.example/drip")
    assert time.monotonic() - before < 3
