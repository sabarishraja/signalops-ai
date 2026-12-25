"""SignalOps as a service: companies register, set themselves up, and never see each other. The operator runs it."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from signalops.providers import LiveResearch
from tests.people import OWNER, FakeSMTP, ask, invite, mail_to, person, register, service_env, sign_in, token_in

ANA, BO = "ana@acme.example", "bo@beta.example"
PRODUCT = {
    "company": "Acme", "description": "Tools for platform teams.", "product": "Acme Gateway", "url": "https://acme.example/gateway",
    "problem": "Teams lose track of who can call which API.", "value": "One place to see and control API access.",
    "buyer": "Head of Platform", "categories": ["api_expansion", "platform_hiring"],
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], ["No network in tests."]))


def home(client):
    return client.get("/api/workspaces").json()[0]


def profile(client, **change):
    return client.post("/api/sellers", json=PRODUCT | change)


def campaign(client, headers=None, **change):
    seller = client.get("/api/settings", headers=headers).json()["sellers"][0]["id"]
    body = {"name": "First", "mode": "live", "urls": ["https://target.example/"], "seller_profile": seller} | change
    return client.post("/api/campaigns", json=body, headers=headers)


def companies(operator):
    response = operator.get("/api/operator/companies")
    assert response.status_code == 200, response.text
    return {item["name"]: item for item in response.json()}


# ---- Registering ---------------------------------------------------------------------------------

def test_a_company_registers_and_owns_an_empty_workspace(service):
    ana = register(ANA)
    workspace = home(ana)
    assert (workspace["name"], workspace["role"], workspace["campaigns"]) == ("Acme", "owner", 0)
    assert workspace["company"] == {"name": "Acme", "website": "https://acme.example/", "run_limit": 25, "runs_used": 0}
    assert ana.get("/api/session").json()["user"]["name"] == "Ana Silva"
    assert ana.get("/api/campaigns").json() == ana.get("/api/accounts").json() == []


def test_nothing_exists_until_the_link_is_used(service):
    service.post("/api/auth/register", json={"company": "Ghost", "website": "ghost.example", "name": "", "email": ANA})
    assert companies(sign_in(OWNER)) == {}


def test_the_operator_hears_about_a_registration(service):
    register(ANA)
    [message] = [item for item in mail_to(OWNER) if "registered" in item["Subject"]]
    assert "Acme" in message.get_content() and ANA in message.get_content()


def test_registering_twice_does_not_make_a_second_company(service):
    register(ANA)
    again = register(ANA, company="Other", website="other.example")
    assert [item["name"] for item in again.get("/api/workspaces").json()] == ["Acme"]


def test_someone_invited_elsewhere_can_still_register_their_own(service):
    ana = register(ANA)
    invite(ana, BO, "viewer", home(ana)["id"])
    bo = person()
    bo.post("/api/auth/verify", json={"token": token_in(mail_to(BO)[-1])})
    register(BO, company="Beta", website="beta.example", client=bo)
    assert {item["name"]: item["role"] for item in bo.get("/api/workspaces").json()} == {"Acme": "viewer", "Beta": "owner"}


@pytest.mark.parametrize("change", [{"company": " "}, {"website": "localhost"}, {"website": "http://10.0.0.1/"}, {"email": "ana"}])
def test_bad_registrations_are_refused(service, change):
    body = {"company": "Acme", "website": "acme.example", "name": "", "email": ANA} | change
    assert service.post("/api/auth/register", json=body).status_code == 422
    assert not FakeSMTP.sent


def test_an_unknown_address_cannot_just_sign_in(service):
    assert ask(service, "stranger@else.example").status_code == 202
    assert mail_to("stranger@else.example") == []


def test_a_company_name_cannot_put_a_link_in_an_email(service):
    service.post("/api/auth/register", json={"company": "Win at evil.example/prize", "website": "acme.example", "name": "", "email": ANA})
    assert "evil.example" not in mail_to(ANA)[-1].get_content() + mail_to(ANA)[-1]["Subject"]


def test_registration_is_only_for_the_service(team):
    assert team.post("/api/auth/register", json={"company": "A", "website": "acme.example", "name": "", "email": ANA}).status_code == 404


def test_the_service_and_the_demo_do_not_mix(monkeypatch, tmp_path):
    from signalops.main import app

    service_env(monkeypatch, tmp_path, SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="x")
    with pytest.raises(RuntimeError, match="SIGNALOPS_PUBLIC"), TestClient(app):
        pass


# ---- Isolation -----------------------------------------------------------------------------------

def test_companies_cannot_see_each_other(service):
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    seller = profile(ana).json()["id"]
    made = campaign(ana).json()["id"]
    there = {"X-SignalOps-Workspace": home(ana)["id"]}
    assert bo.get("/api/campaigns", headers=there).status_code == 404
    assert bo.get(f"/api/campaigns/{made}").status_code == 404
    assert bo.delete(f"/api/sellers/{seller}").status_code == 404
    assert bo.get("/api/settings").json()["sellers"] == []


def test_customers_see_no_built_in_profiles_or_sample_data(service):
    ana = register(ANA)
    settings = ana.get("/api/settings").json()
    assert settings["sellers"] == settings["products"] == []
    assert profile(ana).status_code == 201
    assert campaign(ana, mode="demo").status_code == 422
    assert campaign(ana, seller_profile="kong").status_code == 422


def test_a_new_workspace_joins_the_company_it_was_made_from(service):
    ana = register(ANA)
    made = ana.post("/api/workspaces", json={"name": "Client one"}).json()
    assert made["company"]["name"] == "Acme"
    assert companies(sign_in(OWNER))["Acme"]["workspaces"] == 2


def test_a_company_keeps_its_last_workspace(service):
    ana = register(ANA)
    assert ana.delete("/api/workspaces/" + home(ana)["id"]).status_code == 409
    other = ana.post("/api/workspaces", json={"name": "Client one"}).json()["id"]
    assert ana.delete("/api/workspaces/" + other).status_code == 204


def test_deleting_the_only_person_deletes_the_company(service):
    ana = register(ANA)
    assert ana.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204
    assert companies(sign_in(OWNER)) == {}


# ---- Setup ---------------------------------------------------------------------------------------

def test_a_product_described_by_hand_is_ready_to_use(service):
    ana = register(ANA)
    made = profile(ana)
    assert made.status_code == 201, made.text
    [product] = made.json()["products"]
    assert product["name"] == "Acme Gateway" and product["personas"][0]["role"] == "Head of Platform"
    assert product["question"] and product["disqualifier"]
    assert made.json()["exclude_domains"] == ["acme.example"]
    started = campaign(ana)
    assert ana.post(f"/api/campaigns/{started.json()['id']}/run").status_code == 202
    edit = {key: made.json()[key] for key in ("name", "description", "discovery_topics", "competitor_hint")}
    edit["products"] = [{key: value for key, value in product.items() if key != "url"}]
    assert ana.put(f"/api/sellers/{made.json()['id']}", json=edit).status_code == 200


@pytest.mark.parametrize("change", [{"categories": []}, {"categories": ["nonsense"]}, {"url": "http://127.0.0.1/"}, {"problem": " "}, {"product": ""}])
def test_a_bad_product_is_refused(service, change):
    assert profile(register(ANA), **change).status_code == 422


# ---- Limits --------------------------------------------------------------------------------------

def run(client, campaign_id, headers=None):
    return client.post(f"/api/campaigns/{campaign_id}/run", headers=headers)


def test_the_company_limit_covers_every_workspace_and_survives_deleting_one(service):
    ana, operator = register(ANA), sign_in(OWNER)
    company = companies(operator)["Acme"]["id"]
    assert operator.patch(f"/api/operator/companies/{company}", json={"run_limit": 2}).status_code == 200
    profile(ana)
    assert run(ana, campaign(ana).json()["id"]).status_code == 202
    second = ana.post("/api/workspaces", json={"name": "Two"}).json()["id"]
    there = {"X-SignalOps-Workspace": second}
    ana.post("/api/sellers", json=PRODUCT, headers=there)
    assert run(ana, campaign(ana, there).json()["id"], there).status_code == 202
    assert ana.delete("/api/workspaces/" + second).status_code == 204
    blocked = run(ana, campaign(ana, name="Third").json()["id"])
    assert blocked.status_code == 429 and "2 live runs" in blocked.json()["detail"] and "Contact SignalOps" in blocked.json()["detail"]
    assert companies(operator)["Acme"]["runs_used"] == 2


def test_runs_wait_their_turn(service, monkeypatch):
    from signalops.main import app

    workflow = app.state.workflow
    workflow.max_concurrent = 1
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    profile(ana), profile(bo)
    first, second = campaign(ana).json()["id"], campaign(bo).json()["id"]
    inside, release, seen = threading.Event(), threading.Event(), []

    def research(self, account):
        seen.append(account.campaign_id)
        inside.set()
        assert release.wait(10)
        return [], []

    monkeypatch.setattr(LiveResearch, "research", research)
    one, two = workflow.enqueue(first), workflow.enqueue(second)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(workflow.execute, one.id)
        assert inside.wait(10)
        workflow.execute(two.id)  # Returns at once: the only slot is taken.
        assert workflow.store.run(two.id).status == "queued"
        release.set()
        running.result(20)
    assert seen == [first, second]  # The finishing run started the next.
    assert workflow.store.run(two.id).status not in ("queued", "running")


def test_one_company_cannot_fill_the_queue(service):
    from signalops.main import app

    workflow = app.state.workflow
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    profile(ana), profile(bo)
    for number in range(3):
        workflow.enqueue(campaign(ana, name=f"C{number}").json()["id"])
    refused = run(ana, campaign(ana, name="C4").json()["id"])
    assert refused.status_code == 409 and "3" in refused.json()["detail"]
    assert workflow.enqueue(campaign(bo).json()["id"]).status == "queued"


def test_a_saved_webhook_is_checked_again_at_delivery(monkeypatch):
    from signalops import notify
    from signalops.providers import ProviderError

    def private(url):
        raise ProviderError("A source resolved to a non-public network address.")

    sent = []
    monkeypatch.setattr("signalops.providers.resolve_public_url", private)
    monkeypatch.setattr(notify.httpx, "post", lambda *args, **kwargs: sent.append(args))
    assert notify.Webhook(url="https://rebound.example/hook", public_only=True).send({"event": "test"}) is False
    assert sent == []


# ---- The operator --------------------------------------------------------------------------------

def test_the_operator_sees_accounts_not_work(service):
    ana = register(ANA)
    profile(ana)
    run(ana, campaign(ana, name="SECRET-CAMPAIGN").json()["id"])
    operator = sign_in(OWNER)
    acme = companies(operator)["Acme"]
    assert (acme["status"], acme["people"], acme["campaigns"], acme["runs_used"], acme["run_limit"]) == ("active", 1, 1, 1, 25)
    assert acme["stage"] == "researching"
    detail = operator.get(f"/api/operator/companies/{acme['id']}")
    assert [item["email"] for item in detail.json()["members"]] == [ANA]
    assert "SECRET-CAMPAIGN" not in detail.text and "target.example" not in detail.text and "Acme Gateway" not in detail.text
    assert operator.get("/api/campaigns", headers={"X-SignalOps-Workspace": home(ana)["id"]}).status_code == 404


def test_stages_show_how_far_a_company_got(service):
    ana, operator = register(ANA), sign_in(OWNER)
    assert companies(operator)["Acme"]["stage"] == "registered"
    profile(ana)
    assert companies(operator)["Acme"]["stage"] == "product_added"


def test_only_the_operator_has_the_console(service):
    ana = register(ANA)
    company = companies(sign_in(OWNER))["Acme"]["id"]
    for client in (ana, register(BO, "Beta", "beta.example")):
        assert client.get("/api/operator/companies").status_code == 403
        assert client.get(f"/api/operator/companies/{company}").status_code == 403
        assert client.patch(f"/api/operator/companies/{company}", json={"run_limit": 999}).status_code == 403
        assert client.get("/api/session").json()["operator"] is False
    assert service.get("/api/operator/companies").status_code == 401
    key = ana.post(f"/api/workspaces/{home(ana)['id']}/keys", json={"name": "n8n", "role": "member"}).json()["key"]
    script = person()
    assert script.get("/api/operator/companies", headers={"Authorization": "Bearer " + key}).status_code == 403


def test_a_private_team_server_has_no_console(team):
    assert sign_in(OWNER).get("/api/operator/companies").status_code == 403


def test_suspending_locks_everyone_out_at_once_and_is_reversible(service):
    from signalops.main import app
    from signalops.workflow import BudgetReached

    ana, operator = register(ANA), sign_in(OWNER)
    workspace = home(ana)["id"]
    key = ana.post(f"/api/workspaces/{workspace}/keys", json={"name": "n8n", "role": "viewer"}).json()["key"]
    profile(ana)
    waiting = campaign(ana).json()["id"]
    company = companies(operator)["Acme"]["id"]
    assert operator.patch(f"/api/operator/companies/{company}", json={"status": "suspended"}).json()["status"] == "suspended"
    script = person()
    assert script.get("/api/accounts", headers={"Authorization": "Bearer " + key}).status_code == 403
    assert ana.get("/api/campaigns").status_code == 403
    assert ana.get("/api/campaigns", headers={"X-SignalOps-Workspace": workspace}).status_code in (403, 404)
    assert ana.get("/api/workspaces").json() == []
    assert ana.post("/api/workspaces", json={"name": "Way round"}).status_code == 403
    assert ana.get("/api/session").json()["suspended"] == ["Acme"]
    with pytest.raises(BudgetReached):  # A scheduled check.
        app.state.workflow.enqueue(waiting)
    operator.patch(f"/api/operator/companies/{company}", json={"status": "active"})
    assert ana.get("/api/campaigns").status_code == 200
    log = [(item["action"], item["actor"]) for item in ana.get("/api/audit").json()]
    assert log[:2] == [("company.reactivated", "SignalOps"), ("company.suspended", "SignalOps")]


def test_a_suspended_owner_cannot_register_again(service):
    register(ANA)
    operator = sign_in(OWNER)
    operator.patch(f"/api/operator/companies/{companies(operator)['Acme']['id']}", json={"status": "suspended"})
    again = register(ANA, company="Acme two")
    assert again.get("/api/workspaces").json() == []
    assert list(companies(operator)) == ["Acme"]


@pytest.mark.parametrize("change", [{"run_limit": -1}, {"run_limit": 100_001}, {"status": "gone"}, {}])
def test_bad_operator_changes_are_refused(service, change):
    register(ANA)
    operator = sign_in(OWNER)
    assert operator.patch(f"/api/operator/companies/{companies(operator)['Acme']['id']}", json=change).status_code == 422
    assert operator.patch("/api/operator/companies/none", json={"run_limit": 1}).status_code == 404


def test_the_front_page_sells_the_service_here_and_the_demo_elsewhere(service):
    page = service.get("/").text
    assert 'href="/register"' in page and 'href="/signin"' in page and "live demo" not in page
    assert "Not affiliated with Kong" in page
    assert service.get("/register").status_code == 200
