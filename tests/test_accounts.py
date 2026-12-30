"""Signing in: emailed links, sessions and who is allowed in."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from signalops import accounts
from tests.people import ORIGIN, OWNER, FakeSMTP, accounts_env, ask, invite, join, mail_to, person, sign_in, token_in


def rows(tmp_path, query):
    with sqlite3.connect(tmp_path / "accounts.sqlite3") as connection:
        return connection.execute(query).fetchall()


# ---- Configuration -----------------------------------------------------------------------------

@pytest.mark.parametrize(("change", "message"), [
    ({"SIGNALOPS_BASE_URL": ""}, "SIGNALOPS_BASE_URL"),
    ({"SIGNALOPS_BASE_URL": "http://app.example"}, "https"),
    ({"SIGNALOPS_SMTP_HOST": ""}, "SIGNALOPS_SMTP_HOST"),
    ({"SIGNALOPS_SMTP_FROM": ""}, "SIGNALOPS_SMTP_FROM"),
    ({"SIGNALOPS_OWNER_EMAIL": ""}, "SIGNALOPS_OWNER_EMAIL"),
    ({"SIGNALOPS_OWNER_EMAIL": "not an address"}, "SIGNALOPS_OWNER_EMAIL"),
    ({"SIGNALOPS_SIGNUPS": "everyone"}, "SIGNALOPS_SIGNUPS"),
    ({"SIGNALOPS_BASE_URL": "https://app.example", "SIGNALOPS_SMTP_HOST": "", "SIGNALOPS_EMAIL_CONSOLE": "1"}, "SMTP"),
])
def test_unsafe_settings_stop_the_server(monkeypatch, tmp_path, change, message):
    accounts_env(monkeypatch, tmp_path, **change)
    with pytest.raises(RuntimeError, match=message):
        accounts.AccountsConfig.from_env()


def test_accounts_are_off_by_default(client):
    assert client.get("/api/session").json()["accounts"] is False
    assert client.get("/api/campaigns").status_code == 200
    assert ask(client, OWNER).status_code == 404


def test_localhost_can_print_links_instead_of_sending_mail(monkeypatch, tmp_path, caplog):
    accounts_env(monkeypatch, tmp_path, SIGNALOPS_BASE_URL="http://localhost:8784", SIGNALOPS_SMTP_HOST="", SIGNALOPS_EMAIL_CONSOLE="1")
    from signalops.main import app

    with caplog.at_level("WARNING"), TestClient(app, base_url="http://localhost:8784") as http:
        assert ask(http, OWNER).status_code == 202
    assert "http://localhost:8784/signin#token=" in caplog.text


# ---- Links -------------------------------------------------------------------------------------

def test_everything_needs_a_session_on_a_private_server(team):
    response = team.get("/api/campaigns")
    assert response.status_code == 401
    assert "Sign in" in response.json()["detail"]
    assert team.get("/api/health").status_code == 200
    session = team.get("/api/session").json()
    assert session == {"accounts": True, "hosted": False, "signups": "invite", "user": None, "invitations": [],
                       "operator": False, "suspended": [], "support": "", "terms": ""}


def test_owner_signs_in_and_owns_the_default_workspace(team):
    owner = sign_in(OWNER)
    session = owner.get("/api/session").json()
    assert session["user"]["email"] == OWNER
    listed = owner.get("/api/workspaces").json()
    assert [(item["id"], item["role"]) for item in listed] == [("default", "owner")]
    assert owner.get("/api/campaigns").json()[0]["is_sample"] is True


def test_the_session_cookie_is_protected(team):
    ask(team, OWNER)
    response = team.post("/api/auth/verify", json={"token": token_in(mail_to(OWNER)[-1])})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie and "path=/" in cookie


def test_an_uninvited_address_gets_the_same_answer_and_no_mail(team):
    known, unknown = ask(team, OWNER), ask(team, "stranger@example.com")
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    assert mail_to("stranger@example.com") == []


def test_addresses_are_matched_without_case_or_spaces(team):
    ask(team, "  OWNER@Agency.Example ")
    assert len(mail_to(OWNER)) == 1


@pytest.mark.parametrize("email", ["", "nobody", "a@b", "a b@example.com", "a@example.com\nBcc: x@example.com", "a" * 250 + "@example.com"])
def test_bad_addresses_are_refused(team, email):
    assert ask(team, email).status_code == 422
    assert FakeSMTP.sent == []


def test_a_link_works_once(team):
    ask(team, OWNER)
    token = token_in(mail_to(OWNER)[-1])
    assert person().post("/api/auth/verify", json={"token": token}).status_code == 200
    again = person().post("/api/auth/verify", json={"token": token})
    assert again.status_code == 400
    assert "used or has expired" in again.json()["detail"]


def test_two_uses_at_once_make_one_session(team, tmp_path):
    ask(team, OWNER)
    token = token_in(mail_to(OWNER)[-1])
    people = [person() for _ in range(6)]
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda one: one.post("/api/auth/verify", json={"token": token}).status_code, people))
    assert sorted(codes) == [200, 400, 400, 400, 400, 400]
    assert rows(tmp_path, "SELECT COUNT(*) FROM sessions") == [(1,)]


def test_a_link_expires(team, monkeypatch):
    ask(team, OWNER)
    token = token_in(mail_to(OWNER)[-1])
    real = accounts.moment
    monkeypatch.setattr(accounts, "moment", lambda: real() + accounts.LINK_LIFETIME + accounts.LINK_LIFETIME)
    assert person().post("/api/auth/verify", json={"token": token}).status_code == 400


def test_a_session_expires(team, monkeypatch):
    owner = sign_in(OWNER)
    real = accounts.moment
    monkeypatch.setattr(accounts, "moment", lambda: real() + accounts.SESSION_LIFETIME * 2)
    assert owner.get("/api/campaigns").status_code == 401


def test_nothing_secret_is_stored(team, tmp_path):
    owner = sign_in(OWNER)
    ask(team, OWNER)
    secrets = [token_in(item) for item in mail_to(OWNER)] + [owner.cookies["signalops_session"]]
    with sqlite3.connect(tmp_path / "accounts.sqlite3") as connection:
        dump = "\n".join(connection.iterdump())
    assert not [item for item in secrets if item in dump]


def test_too_many_requests_for_one_address(team):
    codes = [ask(team, OWNER).status_code for _ in range(accounts.PER_ADDRESS_HOURLY + 1)]
    assert codes == [202] * accounts.PER_ADDRESS_HOURLY + [429]
    # An address that may not sign in is limited the same way, so the limit reveals nothing.
    codes = [ask(team, "stranger@example.com").status_code for _ in range(accounts.PER_ADDRESS_HOURLY + 1)]
    assert codes == [202] * accounts.PER_ADDRESS_HOURLY + [429]


def test_too_many_requests_from_one_place(team, monkeypatch):
    monkeypatch.setattr(accounts, "PER_PLACE_HOURLY", 3)
    codes = [ask(team, f"person{number}@example.com").status_code for number in range(4)]
    assert codes == [202, 202, 202, 429]


def test_a_mail_failure_does_not_reach_the_visitor(team, caplog):
    FakeSMTP.broken = True
    assert ask(team, OWNER).status_code == 202
    assert "could not be sent" in caplog.text
    assert OWNER not in caplog.text


def test_the_limit_does_not_store_a_reversible_address(team, tmp_path):
    """An unsalted hash of an IP address can be undone by trying every address."""
    from hashlib import sha256

    ask(team, OWNER)
    stored = str(rows(tmp_path, "SELECT visitor FROM usage"))
    assert "signin-place:" in stored and sha256(b"testclient").hexdigest()[:20] not in stored


# ---- Sessions ----------------------------------------------------------------------------------

def test_sign_out_ends_the_session_on_the_server(team):
    owner = sign_in(OWNER)
    cookie = owner.cookies["signalops_session"]
    assert owner.post("/api/auth/signout").status_code == 204
    replay = person()
    replay.cookies.set("signalops_session", cookie)
    assert replay.get("/api/campaigns").status_code == 401


def test_other_sessions_can_be_listed_and_ended(team):
    first, second = sign_in(OWNER), sign_in(OWNER)
    listed = second.get("/api/me/sessions").json()
    assert len(listed) == 2 and [item["current"] for item in listed].count(True) == 1
    assert second.post("/api/me/sessions/end-others").json() == {"ended": 1}
    assert first.get("/api/campaigns").status_code == 401
    assert second.get("/api/campaigns").status_code == 200


def test_a_person_can_set_their_name(team):
    owner = sign_in(OWNER)
    assert owner.patch("/api/me", json={"name": "Asha Rao"}).json()["name"] == "Asha Rao"
    assert owner.get("/api/session").json()["user"]["name"] == "Asha Rao"


def test_another_site_cannot_use_the_session(team):
    owner = sign_in(OWNER)
    response = owner.post("/api/campaigns", json={"name": "Forged"}, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


# ---- Deleting an account -----------------------------------------------------------------------

def test_deleting_an_account_removes_the_person_and_their_own_workspaces(team, tmp_path):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    mine = ana.post("/api/workspaces", json={"name": "Ana's client"}).json()
    assert ana.request("DELETE", "/api/me", json={"email": "wrong@agency.example"}).status_code == 422
    assert ana.request("DELETE", "/api/me", json={"email": "ana@agency.example"}).status_code == 204
    assert ana.get("/api/campaigns").status_code == 401
    assert rows(tmp_path, f"SELECT COUNT(*) FROM workspaces WHERE id='{mine['id']}'") == [(0,)]
    assert rows(tmp_path, "SELECT COUNT(*) FROM users WHERE email='ana@agency.example'") == [(0,)]
    assert owner.get("/api/workspaces/default/members").json()[0]["email"] == OWNER


def test_an_account_with_a_shared_workspace_must_hand_it_over_first(team):
    owner = sign_in(OWNER)
    response = owner.request("DELETE", "/api/me", json={"email": OWNER})
    assert response.status_code == 409
    assert "My workspace" in response.json()["detail"]


# ---- The public server -------------------------------------------------------------------------

@pytest.fixture
def hosted(tmp_path, monkeypatch):
    accounts_env(monkeypatch, tmp_path, SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="salt", SIGNALOPS_SIGNUPS="open")
    from signalops.main import app

    with TestClient(app, base_url=ORIGIN) as http:
        yield http


def test_open_signup_gives_a_new_person_their_own_workspace(hosted):
    founder = sign_in("founder@startup.example")
    listed = founder.get("/api/workspaces").json()
    assert len(listed) == 1 and listed[0]["role"] == "owner" and listed[0]["id"] != "default"
    assert founder.get("/api/campaigns").json() == []  # The shared sample belongs to the demo.
    assert founder.get("/api/public").json()["enabled"] is False


def test_the_demo_still_works_without_an_account(hosted):
    assert hosted.get("/api/public").json()["enabled"] is True
    assert hosted.get("/api/campaigns").json()[0]["is_sample"] is True
    assert hosted.post("/api/campaigns", json={"name": "Visitor"}).status_code == 201


def test_the_daily_cleanup_keeps_customers_work(hosted):
    from datetime import UTC, datetime, timedelta

    from signalops import public
    from signalops.main import app

    founder = sign_in("founder@startup.example")
    kept = founder.post("/api/campaigns", json={"name": "Customer"}).json()
    visitor = hosted.post("/api/campaigns", json={"name": "Visitor"}).json()
    public.cleanup(app.state.workflow, lambda: None, now=datetime.now(UTC) + timedelta(days=3))
    assert app.state.workflow.store.campaign(kept["id"]) is not None
    assert app.state.workflow.store.campaign(visitor["id"]) is None


def test_an_invite_only_public_server_lets_only_the_owner_in(tmp_path, monkeypatch):
    accounts_env(monkeypatch, tmp_path, SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="salt")
    from signalops.main import app

    with TestClient(app, base_url=ORIGIN) as http:
        ask(http, "stranger@example.com")
        assert mail_to("stranger@example.com") == []
        owner = sign_in(OWNER)
        assert owner.get("/api/workspaces").json()[0]["id"] != "default"


def test_an_invited_person_on_the_public_server_joins_that_workspace(hosted):
    founder = sign_in("founder@startup.example")
    workspace = founder.get("/api/workspaces").json()[0]["id"]
    ana = join(founder, "ana@startup.example", workspace=workspace)
    assert [item["id"] for item in ana.get("/api/workspaces").json()] == [workspace]
    assert invite(ana, "x@startup.example", workspace=workspace).status_code == 403
