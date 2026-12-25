"""What a second review found, once single sign-on, email updates and the service limits ran together."""

import asyncio
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from signalops import notify, profiles, providers, sso
from signalops.providers import LiveResearch, ProviderError
from tests.people import ORIGIN, OWNER, ask, invite, join, mail_to, person, register, sign_in, token_in
from tests.test_companies import ANA, campaign, companies, profile
from tests.test_sso import BO, EVE, ana, company_id, home, idp, operator, ready, server, sso_in, url  # noqa: F401


def flow():
    from signalops.main import app
    return app.state.workflow


def new_workspace(client, name):
    response = client.post("/api/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def names(client):
    return {item["name"]: item["role"] for item in client.get("/api/workspaces").json()}


def member_id(owner, workspace, email):
    return next(item["user_id"] for item in owner.get(f"/api/workspaces/{workspace}/members").json() if item["email"] == email)


# ---- Who owns a company --------------------------------------------------------------------------

def test_the_last_owner_cannot_leave_the_company_to_a_client(service):
    owner = register(ANA)
    client_b, client_c = new_workspace(owner, "Client B"), new_workspace(owner, "Client C")
    bob = join(owner, "bob@b.example", "owner", client_b)
    join(owner, "cat@c.example", "owner", client_c)
    refused = owner.request("DELETE", "/api/me", json={"email": ANA})
    assert refused.status_code == 409 and "Acme" in refused.json()["detail"]
    assert names(bob) == {"Client B": "owner"} and names(owner)["Acme"] == "owner"


def test_a_lone_owner_can_still_close_everything(service):
    owner = register(ANA)
    new_workspace(owner, "Second")
    assert owner.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204


@pytest.mark.parametrize("change", ["remove", "demote"])
def test_an_owner_does_not_return_through_an_invitation_they_sent(service, change):
    owner = register(ANA)
    main, side = home(owner), new_workspace(owner, "Side")
    eve = join(owner, "eve@acme.example", "owner", main)
    for place in (main, side):
        assert invite(eve, "eve@private.example", "owner", place).status_code == 201
    assert invite(owner, "new@acme.example", "member", main).status_code == 201
    where = f"/api/workspaces/{main}/members/{member_id(owner, main, 'eve@acme.example')}"
    assert (owner.delete(where) if change == "remove" else owner.patch(where, json={"role": "viewer"})).status_code in (200, 204)
    assert person().post("/api/auth/verify", json={"token": token_in(mail_to("eve@private.example")[-1])}).status_code != 200
    assert names(person_from(mail_to("new@acme.example")[-1])) == {"Acme": "member"}  # Other people's invitations stay.


def person_from(message):
    client = person()
    assert client.post("/api/auth/verify", json={"token": token_in(message)}).status_code == 200
    return client


def test_an_owner_does_not_return_through_an_older_invitation(service):
    owner = register(ANA)
    main, side = home(owner), new_workspace(owner, "B")
    eve = register("eve@other.example", "Other", "other.example")
    invite(owner, "eve@other.example", "owner", side)
    invite(owner, "eve@other.example", "owner", main)
    waiting = {item["workspace_name"]: item["id"] for item in eve.get("/api/session").json()["invitations"]}
    assert eve.post(f"/api/invitations/{waiting['Acme']}/accept").status_code == 200
    assert owner.delete(f"/api/workspaces/{main}/members/{member_id(owner, main, 'eve@other.example')}").status_code == 204
    assert eve.post(f"/api/invitations/{waiting['B']}/accept").status_code == 404


# ---- One company's single sign-on and another company --------------------------------------------

@pytest.fixture
def both(ready, ana, idp):  # noqa: F811
    """Bo belongs to Acme, which requires single sign-on, and owns a workspace of Beta."""
    beta = register(EVE, "Beta", "beta.example")
    join(beta, BO, "owner", home(beta))
    return beta


def test_a_suspended_company_does_not_lock_people_out_of_another(both, ana, operator, idp):  # noqa: F811
    sso_in(idp, BO)
    assert ana.patch(url(ana), json={"required": True}).status_code == 200
    before = len(mail_to(BO))
    ask(person(), BO)
    assert len(mail_to(BO)) == before  # Required, while Acme is active.
    operator.patch(f"/api/operator/companies/{company_id(operator)}", json={"status": "suspended"})
    ask(person(), BO)
    assert len(mail_to(BO)) == before + 1
    assert names(person_from(mail_to(BO)[-1])) == {"Beta": "owner"}
    with flow().store.connect() as connection:
        longest = connection.execute("SELECT MAX(julianday(expires_at) - julianday(sessions.created_at)) FROM sessions JOIN users ON users.id=user_id "
                                     "WHERE email=? AND sessions.created_at=(SELECT MAX(created_at) FROM sessions)", (BO,)).fetchone()[0]
    assert longest < 1.01  # Acme may be active again tomorrow.


def test_a_suspended_company_alone_still_sends_no_link(ready, ana, operator, idp):  # noqa: F811
    sso_in(idp, BO)
    ana.patch(url(ana), json={"required": True})
    operator.patch(f"/api/operator/companies/{company_id(operator)}", json={"status": "suspended"})
    before = len(mail_to(BO))
    ask(person(), BO)
    assert len(mail_to(BO)) == before


def test_a_full_company_does_not_lock_people_out_of_another(both, idp, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sso, "MAX_PEOPLE", 1)
    client, where = sso_in(idp, BO)
    assert where == "/app" and names(client) == {"Beta": "owner"}


# ---- Limits --------------------------------------------------------------------------------------

def test_parallel_imports_pay_for_their_searches(service, monkeypatch):
    owner = register(ANA)
    profile(owner)
    item = campaign(owner).json()["id"]
    gate, searches = threading.Barrier(4), []

    def discover(self, found):
        searches.append(1)
        gate.wait(20)
        return []

    monkeypatch.setattr(LiveResearch, "discover", discover)
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(owner.post, f"/api/campaigns/{item}/import", json={"companies": [f"co {n} {i}" for i in range(15)]}) for n in range(4)]
        answers = sorted(job.result().status_code for job in jobs)
    assert answers == [200, 422, 422, 422]
    assert owner.get("/api/workspaces").json()[0]["company"]["runs_used"] == len(searches) == 4


def test_new_workspaces_bring_no_new_free_failures(service, monkeypatch):
    owner = register(ANA)
    monkeypatch.setattr(flow(), "model", object())
    calls = []

    def fail(*_):
        calls.append(1)
        raise profiles.ModelUnavailable("x")

    monkeypatch.setattr(profiles, "generate_profile", fail)
    for number in range(3):
        workspace = new_workspace(owner, f"w{number}")
        for _ in range(2):
            owner.post("/api/sellers/generate", json={"website": "x.example"}, headers={"X-SignalOps-Workspace": workspace})
        owner.delete(f"/api/workspaces/{workspace}")
    assert owner.get("/api/workspaces").json()[0]["company"]["runs_used"] == len(calls) - 3 == 3


def test_a_suspended_registrant_stays_suspended_when_a_co_owner_remains(service):
    owner = register(ANA)
    join(owner, "co@acme.example", "owner", home(owner))
    boss = sign_in(OWNER)
    boss.patch(f"/api/operator/companies/{companies(boss)['Acme']['id']}", json={"status": "suspended"})
    assert owner.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204
    register(ANA, "Again")
    assert companies(boss)["Again"]["status"] == "suspended"


def test_a_retry_waits_its_turn(service):
    owner, other = register(ANA), register("bo@beta.example", "Beta", "beta.example")
    profile(owner)
    profile(other)
    mine = campaign(owner).json()["id"]
    old = flow().enqueue(mine)
    flow().cancel(old.id)
    first = flow().enqueue(campaign(other).json()["id"])
    flow().enqueue(mine, old.id)
    with flow().store.connect() as connection:
        assert flow().store.next_queued_run(connection) == first.id


# ---- Slow servers --------------------------------------------------------------------------------

def drip(monkeypatch, robots=b"HTTP/1.1 404 No\r\nContent-Length: 0\r\n\r\n", start=b"HTTP/1.1 200 OK\r\nX: "):
    """A server that sends one byte at a time for ten seconds."""
    listener = socket.create_server(("127.0.0.1", 0))

    def answer(peer):
        with peer:
            try:
                if b"robots" in peer.recv(65536) and robots:
                    peer.sendall(robots)
                    return
                peer.sendall(start)
                end = time.monotonic() + 10
                while time.monotonic() < end:
                    peer.sendall(b"x")
                    time.sleep(.1)
            except OSError:
                pass

    def serve():
        while True:
            try:
                peer, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=answer, args=(peer,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    port = listener.getsockname()[1]
    monkeypatch.setattr(providers, "resolve_public_url", lambda found: providers.PublicTarget(
        "http", "slow.example", port, providers.urlsplit(found).path or "/", "127.0.0.1"))
    monkeypatch.setattr(providers, "HTTP_TIMEOUT", 1)
    return listener


@pytest.mark.parametrize("answers", [
    {}, {"start": b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n"}, {"robots": b""},
    {"robots": b"", "start": b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\n#"},
], ids=["headers", "page", "robots headers", "robots rules"])
def test_a_dripping_website_is_cut_off(monkeypatch, answers):
    listener = drip(monkeypatch, **answers)
    started = time.monotonic()
    with pytest.raises(ProviderError):
        providers.fetch_public_page("http://slow.example/", "a")
    assert time.monotonic() - started < 3
    listener.close()


def test_slow_webhooks_leave_threads_for_everyone_else(service, monkeypatch):
    from signalops.main import WEBHOOK_TESTS, app

    owner, go, sent = register(ANA), threading.Event(), []
    monkeypatch.setattr(notify.Webhook, "send", lambda self, event: bool(sent.append(1)) or go.wait(15))
    monkeypatch.setattr(app.state.integrations, "webhook", lambda workspace: notify.Webhook(url="https://x.example/"))
    cookie = owner.cookies.get("signalops_session")

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN, cookies={"signalops_session": cookie}) as client:
            jobs = [asyncio.create_task(client.post("/api/integrations/webhook/test")) for _ in range(45)]
            await asyncio.sleep(1)
            health = (await asyncio.wait_for(client.get("/api/health"), 4)).status_code
            waiting = len(sent)
            go.set()
            return health, waiting, [answer.status_code for answer in await asyncio.gather(*jobs)]

    health, waiting, answers = asyncio.run(main())
    assert health == 200 and waiting <= 8
    assert answers.count(200) == WEBHOOK_TESTS and answers.count(429) == 45 - WEBHOOK_TESTS
