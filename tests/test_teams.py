"""Teams: roles, invitations, API keys, and that no route forgets to check."""

import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from signalops import accounts
from signalops.providers import LiveResearch
from tests.people import ORIGIN, OWNER, accounts_env, ask, invite, join, mail_to, person, sign_in, token_in

OPEN = {"/api/health", "/api/try-line", "/api/ready", "/api/public", "/api/session", "/api/auth/register", "/api/auth/request", "/api/auth/verify", "/api/auth/signout",
        "/api/auth/sso/lookup", "/api/auth/sso/start", "/api/auth/sso/callback"}  # tests/test_sso.py covers these.
# Feedback is the one change a viewer may make to a workspace; tests/test_feedback.py covers it.
PERSONAL = {"/api/drafts/{draft_id}/feedback", "/api/me", "/api/me/sessions", "/api/me/sessions/end-others", "/api/me/digest", "/api/invitations/{invitation_id}/accept"}


def ws(workspace_id):
    return {"X-SignalOps-Workspace": workspace_id}


def api_routes():
    from signalops.main import app

    return [(method, route.path) for route in app.routes if isinstance(route, APIRoute) and route.path.startswith("/api/")
            for method in route.methods]


def member_id(client, email, workspace="default"):
    return next(item["user_id"] for item in client.get(f"/api/workspaces/{workspace}/members").json() if item["email"] == email)


# ---- Every route -------------------------------------------------------------------------------

def test_every_route_needs_a_session(team):
    checked = 0
    for method, path in api_routes():
        if path in OPEN:
            continue
        response = team.request(method, re.sub(r"{\w+}", "x", path), json={})
        assert response.status_code == 401, (method, path, response.status_code)
        checked += 1
    assert checked > 40


def test_a_viewer_can_change_nothing(team):
    owner = sign_in(OWNER)
    viewer = join(owner, "client@acme.example", "viewer")
    campaign = owner.get("/api/campaigns").json()[0]["id"]
    account = owner.get("/api/accounts").json()[0]["id"]
    draft = owner.get(f"/api/accounts/{account}").json()["drafts"][0]["id"]
    known = {"campaign_id": campaign, "account_id": account, "draft_id": draft, "workspace_id": "default",
             "run_id": owner.get("/api/runs").json()[0]["id"], "user_id": member_id(owner, OWNER), "feedback_id": "x", "company_id": "x"}
    checked = 0
    for method, path in api_routes():
        if method == "GET" or path in OPEN | PERSONAL:
            continue
        response = viewer.request(method, re.sub(r"{(\w+)}", lambda match: known.get(match[1], "x"), path), json={})
        assert response.status_code == 403, (method, path, response.status_code, response.text)
        checked += 1
    assert checked > 20


def test_a_viewer_reads_and_exports(team):
    owner = sign_in(OWNER)
    viewer = join(owner, "client@acme.example", "viewer")
    campaign = viewer.get("/api/campaigns").json()[0]
    assert viewer.get(f"/api/campaigns/{campaign['id']}/report").status_code == 200
    assert viewer.get("/api/export?approved_only=false").status_code == 200
    assert viewer.get("/api/workspaces").json()[0]["role"] == "viewer"


def test_a_member_works_but_does_not_manage(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    campaign = ana.post("/api/campaigns", json={"name": "Ana's", "account_limit": 1})
    assert campaign.status_code == 201
    assert ana.post(f"/api/campaigns/{campaign.json()['id']}/run").status_code == 202
    for method, path, body in [
        ("PATCH", "/api/workspaces/default", {"name": "Mine"}), ("DELETE", "/api/workspaces/default", None),
        ("PUT", "/api/workspaces/default/integrations", {}), ("POST", "/api/workspaces/default/keys", {"name": "k", "role": "viewer"}),
        ("GET", "/api/workspaces/default/keys", None), ("GET", "/api/audit", None), ("POST", "/api/demo/reset", None),
        ("GET", "/api/workspaces/default/download", None), ("GET", "/api/workspaces/default/invitations", None),
    ]:
        assert ana.request(method, path, json=body).status_code == 403, (method, path)


# ---- Separation --------------------------------------------------------------------------------

def test_people_see_only_their_own_workspaces(team):
    owner = sign_in(OWNER)
    acme = owner.post("/api/workspaces", json={"name": "Acme"}).json()
    campaign = owner.post("/api/campaigns", json={"name": "Secret", "account_limit": 1}, headers=ws(acme["id"])).json()
    ana = join(owner, "ana@agency.example")
    assert [item["id"] for item in ana.get("/api/workspaces").json()] == ["default"]
    assert ana.get("/api/campaigns", headers=ws(acme["id"])).status_code == 404
    assert ana.get(f"/api/campaigns?workspace={acme['id']}").status_code == 404
    assert ana.get(f"/api/campaigns/{campaign['id']}").status_code == 404
    for method, path in [("PATCH", ""), ("DELETE", ""), ("GET", "/members"), ("GET", "/integrations"), ("GET", "/download")]:
        assert ana.request(method, f"/api/workspaces/{acme['id']}{path}", json={"name": "x"}).status_code == 404


def test_a_stale_workspace_cookie_falls_back(team):
    owner = sign_in(OWNER)
    owner.cookies.set("signalops_workspace", "someone-elses")
    assert owner.get("/api/campaigns").status_code == 200


def test_the_creator_owns_a_new_workspace(team):
    ana = join(sign_in(OWNER), "ana@agency.example")
    acme = ana.post("/api/workspaces", json={"name": "Acme"}).json()
    assert acme["role"] == "owner"
    assert ana.patch(f"/api/workspaces/{acme['id']}", json={"name": "Acme Corp"}).status_code == 200
    assert ana.delete(f"/api/workspaces/{acme['id']}").status_code == 204


def test_simulated_evidence_is_scoped(team):
    owner = sign_in(OWNER)
    acme = owner.post("/api/workspaces", json={"name": "Acme"}).json()
    account = owner.get("/api/accounts").json()[0]["id"]
    evidence = owner.get(f"/api/accounts/{account}").json()["evidence"][0]["id"]
    assert owner.get(f"/api/demo/evidence/{evidence}").status_code == 200
    assert owner.get(f"/api/demo/evidence/{evidence}?workspace={acme['id']}").status_code == 404


# ---- Invitations and members -------------------------------------------------------------------

def test_an_invitation_names_the_workspace_and_lets_the_person_in(team):
    owner = sign_in(OWNER)
    response = invite(owner, "Ana@Agency.example", "member")
    assert response.status_code == 201
    assert response.json()["email"] == "ana@agency.example" and "token" not in response.text
    message = mail_to("ana@agency.example")[-1]
    assert "My workspace" in message["Subject"] and OWNER in message.get_content()
    ana = person()
    assert ana.post("/api/auth/verify", json={"token": token_in(message)}).status_code == 200
    members = owner.get("/api/workspaces/default/members").json()
    assert {(item["email"], item["role"]) for item in members} == {(OWNER, "owner"), ("ana@agency.example", "member")}
    assert owner.get("/api/workspaces/default/invitations").json() == []


def test_a_revoked_invitation_lets_nobody_in(team):
    owner = sign_in(OWNER)
    created = invite(owner, "ana@agency.example").json()
    token = token_in(mail_to("ana@agency.example")[-1])
    assert owner.delete(f"/api/workspaces/default/invitations/{created['id']}").status_code == 204
    assert person().post("/api/auth/verify", json={"token": token}).status_code == 400


def test_an_expired_invitation_lets_nobody_in(team, monkeypatch):
    owner = sign_in(OWNER)
    invite(owner, "ana@agency.example")
    token = token_in(mail_to("ana@agency.example")[-1])
    real = accounts.moment
    monkeypatch.setattr(accounts, "moment", lambda: real() + accounts.INVITATION_LIFETIME * 2)
    assert person().post("/api/auth/verify", json={"token": token}).status_code == 400


def test_inviting_again_replaces_the_role(team):
    owner = sign_in(OWNER)
    invite(owner, "ana@agency.example", "member")
    invite(owner, "ana@agency.example", "viewer")
    assert [item["role"] for item in owner.get("/api/workspaces/default/invitations").json()] == ["viewer"]


def test_a_member_cannot_be_invited_twice(team):
    owner = sign_in(OWNER)
    join(owner, "ana@agency.example")
    assert invite(owner, "ana@agency.example").status_code == 409


def test_someone_signed_in_can_accept_an_invitation(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    acme = owner.post("/api/workspaces", json={"name": "Acme"}).json()
    invite(owner, "ana@agency.example", "viewer", acme["id"])
    waiting = ana.get("/api/session").json()["invitations"]
    assert [(item["workspace_name"], item["role"]) for item in waiting] == [("Acme", "viewer")]
    stranger = join(owner, "bo@agency.example")
    assert stranger.post(f"/api/invitations/{waiting[0]['id']}/accept").status_code == 404
    assert ana.post(f"/api/invitations/{waiting[0]['id']}/accept").json()["id"] == acme["id"]
    assert {item["id"] for item in ana.get("/api/workspaces").json()} == {"default", acme["id"]}


def test_workspace_names_cannot_put_a_link_in_an_invitation(team):
    owner = sign_in(OWNER)
    bait = owner.post("/api/workspaces", json={"name": "Locked! Visit https://evil.example/now"}).json()
    invite(owner, "ana@agency.example", workspace=bait["id"])
    message = mail_to("ana@agency.example")[-1]
    assert "evil" not in message["Subject"] + message.get_content()


def test_invitation_limits(team, monkeypatch):
    monkeypatch.setattr(accounts, "MAX_PEOPLE", 3)
    owner = sign_in(OWNER)
    assert [invite(owner, f"p{number}@agency.example").status_code for number in range(3)] == [201, 201, 409]
    monkeypatch.setattr(accounts, "MAX_PEOPLE", 50)
    monkeypatch.setattr(accounts, "INVITATIONS_DAILY", 3)
    assert [invite(owner, f"q{number}@agency.example").status_code for number in range(2)] == [201, 429]


def test_removal_takes_effect_at_once(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    ask(team, "ana@agency.example")
    waiting_link = token_in(mail_to("ana@agency.example")[-1])
    assert owner.delete(f"/api/workspaces/default/members/{member_id(owner, 'ana@agency.example')}").status_code == 204
    assert ana.get("/api/campaigns").status_code == 403
    assert ana.post("/api/workspaces", json={"name": "Sneaky"}).status_code == 403
    assert person().post("/api/auth/verify", json={"token": waiting_link}).status_code == 400
    ask(team, "ana@agency.example")
    assert token_in(mail_to("ana@agency.example")[-1]) == waiting_link  # No new mail.


def test_a_client_who_only_views_cannot_create_workspaces(team):
    viewer = join(sign_in(OWNER), "client@acme.example", "viewer")
    assert viewer.post("/api/workspaces", json={"name": "Free ride"}).status_code == 403


def test_a_member_can_leave(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example")
    me = member_id(ana, "ana@agency.example")
    assert ana.delete(f"/api/workspaces/default/members/{member_id(owner, OWNER)}").status_code == 403
    assert ana.delete(f"/api/workspaces/default/members/{me}").status_code == 204


def test_the_last_owner_stays(team):
    owner = sign_in(OWNER)
    join(owner, "ana@agency.example")
    me = member_id(owner, OWNER)
    assert owner.delete(f"/api/workspaces/default/members/{me}").status_code == 409
    assert owner.patch(f"/api/workspaces/default/members/{me}", json={"role": "member"}).status_code == 409


def test_two_owners_demoting_each_other_leave_one(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example", "owner")
    first, second = member_id(owner, OWNER), member_id(owner, "ana@agency.example")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda pair: pair[0].patch(f"/api/workspaces/default/members/{pair[1]}", json={"role": "member"}),
                      [(owner, second), (ana, first)]))
    from signalops.main import app

    roles = [item.role for item in app.state.workflow.store.members("default")]
    assert sorted(roles) == ["member", "owner"]


# ---- API keys ----------------------------------------------------------------------------------

def make_key(owner, role="viewer", workspace="default"):
    response = owner.post(f"/api/workspaces/{workspace}/keys", json={"name": "n8n", "role": role})
    assert response.status_code == 201, response.text
    return response.json()


def bearer(key):
    return {"Authorization": "Bearer " + key}


def test_an_api_key_works_in_its_workspace_only(team):
    owner = sign_in(OWNER)
    acme = owner.post("/api/workspaces", json={"name": "Acme"}).json()
    key = make_key(owner)["key"]
    assert key.startswith("so_")
    script = person()
    assert script.get("/api/campaigns", headers=bearer(key)).json()[0]["is_sample"] is True
    assert script.get("/api/campaigns", headers=bearer(key) | ws(acme["id"])).status_code == 404
    assert script.post("/api/campaigns", json={"name": "No"}, headers=bearer(key)).status_code == 403
    assert [item["id"] for item in script.get("/api/workspaces", headers=bearer(key)).json()] == ["default"]


def test_an_api_key_can_write_but_never_manage(team):
    owner = sign_in(OWNER)
    key = make_key(owner, "member")["key"]
    script = person()
    assert script.post("/api/campaigns", json={"name": "From n8n"}, headers=bearer(key)).status_code == 201
    assert script.post("/api/workspaces", json={"name": "No"}, headers=bearer(key)).status_code == 403
    assert script.get("/api/me/sessions", headers=bearer(key)).status_code == 403
    assert script.get("/api/audit", headers=bearer(key)).status_code == 403
    assert owner.post("/api/workspaces/default/keys", json={"name": "n", "role": "owner"}).status_code == 422


def test_a_key_is_shown_once_and_can_be_revoked(team):
    owner = sign_in(OWNER)
    created = make_key(owner)
    listed = owner.get("/api/workspaces/default/keys").json()
    assert created["key"] not in str(listed) and listed[0]["name"] == "n8n"
    assert owner.delete(f"/api/workspaces/default/keys/{created['id']}").status_code == 204
    assert person().get("/api/campaigns", headers=bearer(created["key"])).status_code == 401


def test_a_wrong_key_is_refused_even_with_a_session(team):
    owner = sign_in(OWNER)
    assert owner.get("/api/campaigns", headers=bearer("so_wrong")).status_code == 401


def test_keys_go_when_the_owner_who_made_them_goes(team):
    owner = sign_in(OWNER)
    ana = join(owner, "ana@agency.example", "owner")
    key = make_key(ana)["key"]
    owner.patch(f"/api/workspaces/default/members/{member_id(owner, 'ana@agency.example')}", json={"role": "member"})
    assert person().get("/api/campaigns", headers=bearer(key)).status_code == 401


# ---- Daily live runs on the public server ------------------------------------------------------

def test_a_customer_has_their_own_daily_live_runs(tmp_path, monkeypatch):
    accounts_env(monkeypatch, tmp_path, SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="salt", SIGNALOPS_SIGNUPS="open",
                 SIGNALOPS_ACCOUNT_DAILY_RUNS="2", SIGNALOPS_SITE_DAILY_RUNS="3")
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], ["No network in tests."]))
    from signalops.main import app

    def run(client):
        campaign = client.post("/api/campaigns", json={"name": "Live", "mode": "live", "urls": ["https://acme.example/"]}).json()
        return client.post(f"/api/campaigns/{campaign['id']}/run").status_code

    with TestClient(app, base_url=ORIGIN):
        first, second = sign_in("a@one.example"), sign_in("b@two.example")
        assert first.get("/api/public").json()["live_runs_left"] == 2
        assert [run(first) for _ in range(2)] == [202, 202]
        # Another workspace of the same owner shares the budget, so creating workspaces buys nothing.
        first.headers.update(ws(first.post("/api/workspaces", json={"name": "Second"}).json()["id"]))
        assert first.get("/api/public").json()["live_runs_left"] == 0
        assert run(first) == 429
        assert [run(second) for _ in range(2)] == [202, 429]  # The whole site's limit still holds.


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_integrations_stay_off_on_the_public_server(tmp_path, monkeypatch, method):
    accounts_env(monkeypatch, tmp_path, SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="salt", SIGNALOPS_SIGNUPS="open")
    from signalops.main import app

    with TestClient(app, base_url=ORIGIN):
        founder = sign_in("founder@startup.example")
        workspace = founder.get("/api/workspaces").json()[0]["id"]
        assert founder.request(method, f"/api/workspaces/{workspace}/integrations", json={}).status_code == 403
