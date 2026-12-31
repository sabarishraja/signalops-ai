"""SignalOps as a service: companies register, set themselves up, and never see each other. The operator runs it."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from signalops.providers import LiveResearch
from tests.people import DETAILS, OWNER, FakeSMTP, ask, invite, join, mail_to, person, register, service_env, sign_in, token_in

ANA, BO = "ana@acme.example", "bo@beta.example"
NOT_LEAVING = {"company": "Acme", "contract": None, "closes_at": None, "closed_by_operator": False}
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
    assert workspace["company"] == {"name": "Acme", "website": "https://acme.example/", "run_limit": 25, "runs_used": 0, "closes_at": None}
    assert ana.get("/api/session").json()["user"]["name"] == "Ana Silva"
    assert ana.get("/api/campaigns").json() == ana.get("/api/accounts").json() == []


def test_nothing_exists_until_the_link_is_used(service):
    service.post("/api/auth/register", json=DETAILS | {"company": "Ghost", "website": "ghost.example", "email": ANA})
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
    body = DETAILS | {"company": "Acme", "website": "acme.example", "email": ANA} | change
    assert service.post("/api/auth/register", json=body).status_code == 422
    assert not FakeSMTP.sent


def test_an_unknown_address_cannot_just_sign_in(service):
    assert ask(service, "stranger@else.example").status_code == 202
    assert mail_to("stranger@else.example") == []


def test_a_company_name_cannot_put_a_link_in_an_email(service):
    service.post("/api/auth/register", json=DETAILS | {"company": "Win at evil.example/prize", "website": "acme.example", "email": ANA})
    assert "evil.example" not in mail_to(ANA)[-1].get_content() + mail_to(ANA)[-1]["Subject"]


def test_registration_is_only_for_the_service(team):
    assert team.post("/api/auth/register", json=DETAILS | {"company": "A", "website": "acme.example", "email": ANA}).status_code == 404


def test_the_service_and_the_demo_do_not_mix(monkeypatch, tmp_path):
    from signalops.main import app

    service_env(monkeypatch, tmp_path, SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="x")
    with pytest.raises(RuntimeError, match="SIGNALOPS_PUBLIC"), TestClient(app):
        pass


# ---- The company's details and its responsible person ------------------------------------------------

def details_url(client):
    return f"/api/workspaces/{home(client)['id']}/company"


def me(client):
    return client.get("/api/session").json()["user"]["id"]


def edit(client, **change):
    return {"industry": "Logistics", "size": "51-200", "country": "Spain", "name": "Ana Maria Silva", "job_title": "CEO", "person_id": me(client)} | change


def raw_details():
    """The table as stored, so a test sees what is really left."""
    from signalops.main import app

    with app.state.workflow.store.connect() as connection:
        return [row[0] for row in connection.execute("SELECT payload FROM company_details")]


def test_a_registration_keeps_the_company_details(service):
    ana = register(ANA, industry="  Freight \n software ")
    found = ana.get(details_url(ana)).json()
    assert found.pop("confirmed_at")[:2] == "20"
    assert found == {"industry": "Freight software", "size": "11-50", "country": "Portugal", "name": "Ana Silva", "job_title": "Managing Director",
                     "person_id": me(ana), "editable": True, "terms_version": "", "terms_accepted_at": None, **NOT_LEAVING}


@pytest.mark.parametrize(("change", "says"), [
    ({"confirmed": False}, "Confirm that you are allowed"), ({"industry": " "}, "industry"), ({"size": ""}, "company size"),
    ({"country": ""}, "country"), ({"name": ""}, "full name"), ({"job_title": ""}, "job title")])
def test_a_registration_without_a_detail_says_what_is_missing(service, change, says):
    body = DETAILS | {"company": "Acme", "website": "acme.example", "email": ANA}
    answer = service.post("/api/auth/register", json=body | change)
    assert answer.status_code == 422 and says in answer.json()["detail"]
    left_out = {key: value for key, value in body.items() if key not in change}
    answer = service.post("/api/auth/register", json=left_out)
    assert answer.status_code == 422 and says in answer.json()["detail"]
    assert not FakeSMTP.sent


@pytest.mark.parametrize("change", [{"size": "12"}, {"industry": "x" * 81}, {"country": "x" * 61}, {"job_title": "x" * 81}, {"phone": "1"}])
def test_details_that_do_not_fit_are_refused(service, change):
    body = DETAILS | {"company": "Acme", "website": "acme.example", "email": ANA} | change
    assert service.post("/api/auth/register", json=body).status_code == 422
    assert not FakeSMTP.sent


def test_a_registration_from_before_the_details_still_completes(service):
    from signalops.main import app

    service.post("/api/auth/register", json=DETAILS | {"company": "Acme", "website": "acme.example", "email": ANA})
    with app.state.workflow.store.connect(write=True) as connection:
        old = '{"email": "ana@acme.example", "company": "Acme", "website": "https://acme.example/", "name": ""}'
        connection.execute("UPDATE registrations SET payload=?", (old,))
    ana = person()
    assert ana.post("/api/auth/verify", json={"token": token_in(mail_to(ANA)[-1])}).status_code == 200
    assert home(ana)["name"] == "Acme" and raw_details() == []
    blank = {"industry": "", "size": "", "country": "", "name": "", "job_title": "", "person_id": "", "confirmed_at": None}
    assert ana.get(details_url(ana)).json() == blank | {"editable": True, "terms_version": "", "terms_accepted_at": None, **NOT_LEAVING}
    operator = sign_in(OWNER)
    assert operator.get(f"/api/operator/companies/{companies(operator)['Acme']['id']}").json()["details"] is None
    assert ana.get(f"/api/workspaces/{home(ana)['id']}/download").json()["company_details"] == []
    # They can add them now. Nobody ticked the box, so there is still no confirmation.
    assert ana.put(details_url(ana), json=edit(ana)).json()["confirmed_at"] is None
    assert ana.get(details_url(ana)).json()["industry"] == "Logistics"


def test_an_owner_changes_the_details_and_the_log_names_nobody(service):
    ana = register(ANA)
    before = ana.get(details_url(ana)).json()
    saved = ana.put(details_url(ana), json=edit(ana))
    assert saved.status_code == 200, saved.text
    assert saved.json() == before | edit(ana)
    assert ana.get(details_url(ana)).json() == saved.json()
    event = ana.get("/api/audit").json()[0]
    assert (event["action"], event["summary"]) == ("workspace.company_changed", "Industry, size, country, responsible person")
    ana.put(details_url(ana), json=edit(ana))  # The same again is not a change.
    ana.put(details_url(ana), json=edit(ana, country="France"))
    log = [(item["action"], item["summary"]) for item in ana.get("/api/audit").json()]
    assert log[0] == ("workspace.company_changed", "Country") and log[1][1].startswith("Industry")
    operator = sign_in(OWNER)
    assert operator.get(f"/api/operator/companies/{companies(operator)['Acme']['id']}").json()["history"] == []  # Not the operator's change.


@pytest.mark.parametrize("change", [{"industry": " "}, {"size": ""}, {"size": "many"}, {"country": ""}, {"name": ""}, {"job_title": ""}, {"person_id": "x"},
                                    {"confirmed_at": "2020-01-01"}])
def test_bad_detail_changes_are_refused(service, change):
    ana = register(ANA)
    before = raw_details()
    assert ana.put(details_url(ana), json=edit(ana, **change)).status_code == 422
    assert raw_details() == before


def test_the_responsible_person_is_an_owner_with_an_account(service):
    ana = register(ANA)
    bo = join(ana, BO, "member", home(ana)["id"])
    refused = ana.put(details_url(ana), json=edit(ana, name="Bo", person_id=me(bo)))
    assert refused.status_code == 422 and "owner" in refused.json()["detail"]
    ana.patch(f"/api/workspaces/{home(ana)['id']}/members/{me(bo)}", json={"role": "owner"})
    assert ana.put(details_url(ana), json=edit(ana, name="Bo", person_id=me(bo))).json()["name"] == "Bo"


def test_colleagues_read_the_details_but_do_not_change_them(service):
    ana = register(ANA)
    main = home(ana)["id"]
    side = ana.post("/api/workspaces", json={"name": "Client one"}).json()["id"]
    for email, role, place in (("vi@acme.example", "viewer", main), ("mo@acme.example", "member", main)):
        client = join(ana, email, role, place)
        found = client.get(f"/api/workspaces/{place}/company")
        assert found.status_code == 200 and found.json()["name"] == "Ana Silva" and found.json()["editable"] is False
        assert client.put(f"/api/workspaces/{place}/company", json=edit(ana)).status_code == 403
    client = join(ana, BO, "owner", side)  # Someone invited to one side workspace may be a customer of the company.
    refused = client.get(f"/api/workspaces/{side}/company")
    assert refused.status_code == 403 and "Ana" not in refused.text
    assert ana.get(f"/api/workspaces/{side}/company").json()["name"] == "Ana Silva"
    assert ana.put(f"/api/workspaces/{side}/company", json=edit(ana)).status_code == 403  # The company is run from its first workspace.
    key = ana.post(f"/api/workspaces/{main}/keys", json={"name": "n8n", "role": "member"}).json()["key"]
    assert person().put(f"/api/workspaces/{main}/company", json=edit(ana), headers={"Authorization": "Bearer " + key}).status_code == 403
    assert ana.get(details_url(ana)).json()["industry"] == "Software"


def test_another_company_and_a_stranger_get_nothing(service):
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    for client, status in ((bo, 404), (sign_in(OWNER), 404), (person(), 401)):
        assert client.get(details_url(ana)).status_code == status
        assert client.put(details_url(ana), json=edit(ana)).status_code == status
    assert ana.get(details_url(ana)).json()["industry"] == "Software"


def test_details_are_only_for_the_service(team):
    owner = sign_in(OWNER)
    body = {"industry": "A", "size": "1-10", "country": "B", "name": "C", "job_title": "D", "person_id": me(owner)}
    assert owner.get("/api/workspaces/default/company").status_code == owner.put("/api/workspaces/default/company", json=body).status_code == 404


def test_the_public_demo_has_no_company_details(make_client):
    body = {"industry": "A", "size": "1-10", "country": "B", "name": "C", "job_title": "D", "person_id": "x"}
    http, _ = make_client(public_mode=True)
    with http:
        assert http.get("/api/workspaces/default/company").status_code == http.put("/api/workspaces/default/company", json=body).status_code == 403


def test_the_operator_sees_the_details(service):
    register(ANA)
    operator = sign_in(OWNER)
    details = operator.get(f"/api/operator/companies/{companies(operator)['Acme']['id']}").json()["details"]
    assert (details["industry"], details["size"], details["country"], details["name"], details["job_title"]) == \
        ("Software", "11-50", "Portugal", "Ana Silva", "Managing Director")
    assert details["confirmed_at"]


def test_the_main_workspace_downloads_with_the_details(service):
    ana = register(ANA)
    side = ana.post("/api/workspaces", json={"name": "Client one"}).json()["id"]
    [found] = ana.get(f"/api/workspaces/{home(ana)['id']}/download").json()["company_details"]
    assert found["industry"] == "Software" and found["name"] == "Ana Silva"
    assert ana.get(f"/api/workspaces/{side}/download").json()["company_details"] == []


# ---- Deleting the responsible person ------------------------------------------------------------------

def delete_account(client, email):
    assert client.request("DELETE", "/api/me", json={"email": email}).status_code == 204


def nobody(client):
    found = client.get(details_url(client)).json()
    assert (found["name"], found["job_title"], found["person_id"]) == ("", "", "")
    assert "Ana" not in "".join(raw_details()) and "Director" not in "".join(raw_details())
    return found


def test_deleting_the_responsible_person_removes_their_name_and_title(service):
    ana = register(ANA)
    bo = join(ana, BO, "owner", home(ana)["id"])
    delete_account(ana, ANA)
    left = nobody(bo)
    assert left["industry"] == "Software" and left["confirmed_at"]
    operator = sign_in(OWNER)
    assert operator.get(f"/api/operator/companies/{companies(operator)['Acme']['id']}").json()["details"]["name"] == ""


def test_someone_who_left_the_company_first_is_removed_too(service):
    ana = register(ANA)
    main = home(ana)["id"]
    bo = join(ana, BO, "owner", main)
    assert ana.delete(f"/api/workspaces/{main}/members/{me(ana)}").status_code == 204
    assert bo.get(details_url(bo)).json()["name"] == "Ana Silva"
    delete_account(ana, ANA)
    nobody(bo)


def test_only_the_named_person_is_removed(service):
    ana = register(ANA)
    bo = join(ana, BO, "owner", home(ana)["id"])
    url = details_url(ana)
    ana.put(url, json=edit(ana, name="Bo Berg", job_title="COO", person_id=me(bo)))
    delete_account(ana, ANA)  # She registered the company, but someone else is responsible now.
    assert bo.get(url).json()["name"] == "Bo Berg"


def test_closing_a_company_deletes_its_details(service):
    ana = register(ANA)
    ana.post("/api/workspaces", json={"name": "Client one"})
    register(BO, "Beta", "beta.example", name="Bo Berg")
    delete_account(ana, ANA)
    assert ["Bo Berg" in item for item in raw_details()] == [True]


def test_deleting_a_side_workspace_keeps_the_details(service):
    ana = register(ANA)
    side = ana.post("/api/workspaces", json={"name": "Client one"}).json()["id"]
    assert ana.delete("/api/workspaces/" + side).status_code == 204
    assert ana.get(details_url(ana)).json()["name"] == "Ana Silva"


def test_a_registration_still_waiting_goes_with_the_account(service):
    from signalops.main import app

    ana = register(ANA)
    ana.post("/api/auth/register", json=DETAILS | {"company": "Second", "website": "second.example", "email": ANA})
    delete_account(ana, ANA)
    with app.state.workflow.store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 0


def test_an_account_deleted_by_the_previous_release_is_cleared_at_startup(service):
    from signalops.main import app

    store = app.state.workflow.store
    ana = register(ANA)
    bo = join(ana, BO, "owner", home(ana)["id"])
    with store.connect(write=True) as connection:
        connection.execute("DELETE FROM users WHERE email=?", (ANA,))
    store.initialize(keep_queued=True)
    nobody(bo)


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
