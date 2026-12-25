"""Ways a stranger who registered a company could reach, cost or slow down someone else. Each was a real finding."""

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from signalops import notify, profiles, providers
from signalops.models import Alert
from signalops.providers import LiveResearch
from tests.people import OWNER, join, mail_to, register, service_env, sign_in
from tests.test_companies import ANA, BO, campaign, companies, home, profile, run
from tests.test_profiles import fake_fetch

EVE = "eve@else.example"


def flow():
    from signalops.main import app

    return app.state.workflow


def member_id(client):
    return client.get("/api/session").json()["user"]["id"]


def names(client):
    return {item["name"]: item for item in client.get("/api/workspaces").json()}


# ---- Who controls a company's workspaces -------------------------------------------------------

def test_only_company_owners_make_workspaces_and_all_of_them_own_each_one(service):
    ana = register(ANA)
    main = home(ana)["id"]
    eve, bo = join(ana, EVE, "member", main), join(ana, BO, "owner", main)
    assert eve.post("/api/workspaces", json={"name": "Side"}).status_code == 403
    side = bo.post("/api/workspaces", json={"name": "Side"}).json()["id"]
    assert names(ana)["Side"]["role"] == "owner"
    header = {"X-SignalOps-Workspace": side}
    # Neither can push the other out of one workspace: their place comes from the company's main one.
    assert bo.delete(f"/api/workspaces/{side}/members/{member_id(ana)}", headers=header).status_code == 409
    # Removed from the company, Bo loses every workspace, including the one Bo made.
    assert ana.delete(f"/api/workspaces/{main}/members/{member_id(bo)}").status_code == 204
    assert bo.get("/api/workspaces").json() == []
    assert ana.get("/api/campaigns", headers=header).status_code == 200


def test_a_new_company_owner_gets_the_other_workspaces_and_a_demoted_one_follows(service):
    ana = register(ANA)
    main = home(ana)["id"]
    ana.post("/api/workspaces", json={"name": "Side"})
    bo = join(ana, BO, "member", main)
    assert set(names(bo)) == {"Acme"}
    ana.patch(f"/api/workspaces/{main}/members/{member_id(bo)}", json={"role": "owner"})
    assert names(bo)["Side"]["role"] == "owner"
    ana.patch(f"/api/workspaces/{main}/members/{member_id(bo)}", json={"role": "viewer"})
    assert names(bo)["Side"]["role"] == "viewer"


def test_the_main_workspace_stays_and_with_it_the_operators_history(service):
    ana, operator = register(ANA), sign_in(OWNER)
    company = companies(operator)["Acme"]["id"]
    operator.patch(f"/api/operator/companies/{company}", json={"run_limit": 3})
    main = home(ana)["id"]
    side = ana.post("/api/workspaces", json={"name": "Two"}).json()["id"]
    assert names(ana)["Acme"]["deletable"] is False and names(ana)["Two"]["deletable"] is True
    assert ana.delete(f"/api/workspaces/{main}").status_code == 409
    assert ana.delete(f"/api/workspaces/{side}").status_code == 204
    assert operator.get(f"/api/operator/companies/{company}").json()["history"]


def test_one_companys_workspaces_do_not_use_up_anothers(service, monkeypatch):
    monkeypatch.setattr("signalops.main.MAX_WORKSPACES", 2)
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    assert ana.post("/api/workspaces", json={"name": "Two"}).status_code == 201
    assert ana.post("/api/workspaces", json={"name": "Three"}).status_code == 409
    assert bo.post("/api/workspaces", json={"name": "Two"}).status_code == 201


# ---- Registering -------------------------------------------------------------------------------

def test_a_suspended_owner_cannot_start_again_by_deleting_the_account(service):
    ana, operator = register(ANA), sign_in(OWNER)
    operator.patch(f"/api/operator/companies/{companies(operator)['Acme']['id']}", json={"status": "suspended"})
    assert ana.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204
    again = register(ANA, "Fresh", "fresh.example")
    assert companies(operator)["Fresh"]["status"] == "suspended"
    assert again.get("/api/campaigns").status_code == 403
    assert "suspended" in mail_to(OWNER)[-1].get_content()
    # Someone else at the same website is not punished for it.
    register(BO, "Acme", "acme.example")
    assert companies(operator)["Acme"]["status"] == "active"


def test_a_founder_who_left_can_register_another_company(service):
    ana = register(ANA)
    main = home(ana)["id"]
    join(ana, BO, "owner", main)
    assert ana.delete(f"/api/workspaces/{main}/members/{member_id(ana)}").status_code == 204
    assert set(names(register(ANA, "New Co", "newco.example"))) == {"New Co"}


def test_a_registration_cannot_write_its_own_lines_in_the_operators_email(service):
    register(ANA, name="Ana\n\nACTION REQUIRED:\nhttps://evil.example/login", company="Pay\nnow www.evil.example")
    text = mail_to(OWNER)[-1].get_content()
    assert "evil.example" not in text and "ACTION" not in text


def test_the_console_is_closed_in_every_other_mode(service, monkeypatch, tmp_path):
    register(ANA)
    service_env(monkeypatch, tmp_path, SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="x")
    monkeypatch.setenv("SIGNALOPS_SIGNUPS", "open")
    from signalops.main import app

    for accounts in ("1", ""):
        monkeypatch.setenv("SIGNALOPS_ACCOUNTS", accounts)
        with TestClient(app, base_url=str(service.base_url)) as visitor:
            assert visitor.get("/api/operator/companies").status_code in (401, 403)


# ---- Spending ----------------------------------------------------------------------------------

def generating(monkeypatch, answer):
    calls = []

    class Model:
        model = "m"

        def draft_profile(self, pages, categories):
            calls.append(1)
            return answer()

    monkeypatch.setattr(profiles, "fetch_page_and_links", fake_fetch)
    flow().model = Model()
    return calls


def test_a_model_call_that_finds_no_product_still_counts(service, monkeypatch):
    ana, operator = register(ANA), sign_in(OWNER)
    operator.patch(f"/api/operator/companies/{companies(operator)['Acme']['id']}", json={"run_limit": 1})
    calls = generating(monkeypatch, lambda: {"products": []})
    codes = [ana.post("/api/sellers/generate", json={"website": "acme.example"}).status_code for _ in range(4)]
    assert codes == [422, 429, 429, 429] and len(calls) == 1


def test_a_model_that_keeps_failing_is_free_only_a_few_times(service, monkeypatch):
    def broken():
        raise providers.ProviderError("Model provider is unavailable.")

    ana = register(ANA)
    generating(monkeypatch, broken)
    for _ in range(5):
        assert ana.post("/api/sellers/generate", json={"website": "acme.example"}).status_code == 502
    assert home(ana)["company"]["runs_used"] == 2  # The first three were returned.


def test_cancelling_a_queued_run_frees_its_place_and_returns_it(service):
    ana = register(ANA)
    profile(ana)
    flow().max_concurrent = 0
    ids = [campaign(ana, name=f"c{n}").json()["id"] for n in range(4)]
    for item in ids[:3]:
        started = run(ana, item).json()["id"]
        assert ana.post(f"/api/runs/{started}/cancel").json()["status"] == "cancelled"
    assert home(ana)["company"]["runs_used"] == 0
    assert run(ana, ids[3]).status_code == 202


# ---- Slowing others down -----------------------------------------------------------------------

def test_a_slow_import_does_not_hold_up_another_company(service, monkeypatch):
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    profile(ana)
    item = campaign(ana).json()["id"]
    searching, go = threading.Event(), threading.Event()

    def discover(self, found):
        searching.set()
        go.wait(20)
        return []

    monkeypatch.setattr(LiveResearch, "discover", discover)
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(ana.post, f"/api/campaigns/{item}/import", json={"companies": ["x.example"]})
        assert searching.wait(10)
        started = time.monotonic()
        assert profile(bo).status_code == 201
        assert time.monotonic() - started < 3
        go.set()
        assert waiting.result().status_code == 200


def test_a_slow_webhook_does_not_hold_up_the_queue(service, monkeypatch):
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    profile(ana)
    profile(bo)
    work = flow()
    work.max_concurrent = 1
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], []))
    monkeypatch.setattr(work.store, "take_undelivered", lambda run_id: ["alert"])
    go = threading.Event()
    work.on_alerts = lambda found, alerts: go.wait(20)
    runs = [work.enqueue(campaign(who).json()["id"]).id for who in (ana, bo)]
    started = time.monotonic()
    work.execute(runs[0])
    assert time.monotonic() - started < 10 and work.store.run(runs[1]).finished_at
    go.set()


def test_other_companies_alerts_do_not_hide_yours(service):
    ana, bo = register(ANA), register(BO, "Beta", "beta.example")
    profile(ana)
    profile(bo)
    theirs, mine = campaign(ana).json()["id"], campaign(bo).json()["id"]

    def alert(number, campaign_id, at):
        return Alert(id=str(number), campaign_id=campaign_id, run_id="r", account_id="a", account_name="n", account_domain="d", signal_id="s",
                     category="c", kind="new_signal", evidence_ids=["e"], explanation="e", created_at=at)

    with flow().store.connect(write=True) as connection:
        flow().store.write_alerts(connection, [alert("b", mine, "2026-01-01")] + [alert(n, theirs, "2026-02-01") for n in range(1000)])
    assert [item["id"] for item in bo.get("/api/alerts").json()] == ["b"]


# ---- Webhooks saved by customers ---------------------------------------------------------------

def test_a_delivery_connects_only_to_the_address_that_was_checked(monkeypatch):
    lookups, reached = [], []

    def lookup(host, port, *args, **kwargs):
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34" if len(lookups) % 2 else "127.0.0.1", int(port)))]

    def connect(address, timeout=None, **kwargs):
        reached.append(address[0])
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(socket, "create_connection", connect)
    assert notify.Webhook(url="https://rebind.example/x", public_only=True).send({"event": "test"}) is False
    assert reached == ["93.184.216.34"]  # The second try resolved to this computer and was refused.


@pytest.mark.parametrize("drip", ["headers", "body"])
def test_an_endpoint_that_drips_its_answer_is_cut_off(monkeypatch, drip):
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]

    def serve():
        peer, _ = server.accept()
        with peer:
            peer.recv(65536)
            try:
                peer.sendall(b"HTTP/1.1 200 OK\r\n" + (b"Content-Length: 100000\r\n\r\n" if drip == "body" else b""))
                for _ in range(60):
                    peer.sendall(b"x")
                    time.sleep(0.1)
            except OSError:
                pass

    threading.Thread(target=serve, daemon=True).start()
    target = providers.PublicTarget("http", "slow.example", port, "/", "127.0.0.1")
    monkeypatch.setattr(providers, "resolve_public_url", lambda url: target)
    started = time.monotonic()
    if drip == "body":  # The status is enough: the body is never read.
        assert providers.post_public("http://slow.example/", b"{}", {}, 1.0) == 200
    else:
        with pytest.raises(providers.ProviderError):
            providers.post_public("http://slow.example/", b"{}", {}, 1.0)
    assert time.monotonic() - started < 3
    server.close()
