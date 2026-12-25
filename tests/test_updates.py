"""Email updates: one after a person's first run, and a weekly digest for people who ask for it."""

import re
import sqlite3
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy
from uuid import uuid4

import pytest

from signalops import updates
from signalops.models import Alert, CompanyChange
from signalops.store import Store
from tests.people import ORIGIN, OWNER, FakeSMTP, join, mail_to, person, register, sign_in
from tests.test_teams import member_id, ws

ANA = "ana@agency.example"
NOW = datetime.now(UTC)
WEEK = timedelta(days=7)


def service():
    from signalops.main import app

    return app.state.accounts


def store():
    return service().store


def tick(after=timedelta()):
    FakeSMTP.sent.clear()
    updates.tick(service(), datetime.now(UTC) + after)
    return list(FakeSMTP.sent)


def new_campaign(client, headers=None, name="Mine"):
    return client.post("/api/campaigns", json={"name": name, "mode": "demo", "account_limit": 6}, headers=headers).json()


def run(client, campaign, headers=None):
    response = client.post(f"/api/campaigns/{campaign['id']}/run", headers=headers)
    assert response.status_code == 202, response.text
    return response.json()


def digest(client, weekly=True):
    response = client.put("/api/me/digest", json={"weekly": weekly})
    assert response.status_code == 200, response.text
    return response.json()


def change(campaign_id, name="Northwind", kind="new_signal", category="AI infrastructure"):
    alert = Alert(id=str(uuid4()), campaign_id=campaign_id, run_id="r", account_id="a", account_name=name, account_domain="x.example",
                  signal_id="s", category=category, kind=kind, evidence_ids=["e"], explanation="See https://evil.example now",
                  created_at=datetime.now(UTC).isoformat(timespec="milliseconds"))
    with store().connect(write=True) as connection:
        store().write_alerts(connection, [alert])


def unsubscribe_path(message):
    return re.search(rf"{ORIGIN}(/unsubscribe\?token=[\w-]+)", message.get_content()).group(1)


# ---- The first run -------------------------------------------------------------------------------

def test_the_first_run_sends_one_email_with_its_numbers(team):
    owner = sign_in(OWNER)
    campaign = new_campaign(owner)
    run(owner, campaign)
    [message] = tick()
    text = message.get_content()
    accounts = [owner.get(f"/api/accounts/{item['id']}").json() for item in owner.get("/api/accounts", params={"campaign_id": campaign["id"]}).json()]
    ready = sum(draft["review"]["status"] == "pass" for item in accounts for draft in item["drafts"])
    held = sum(not item["strongest_signal"] and all(draft["review"]["status"] != "pass" for draft in item["drafts"]) for item in accounts)
    assert message["To"] == OWNER and ready
    assert f"Accounts researched: {len(accounts)}" in text and f"Drafts ready for review: {ready}" in text and f"Accounts held: {held}" in text
    assert f"{ORIGIN}/app?workspace=default#review" in text
    assert tick() == []
    run(owner, campaign)
    run(owner, new_campaign(owner))
    assert tick() == []


def test_each_workspace_has_its_own_first_run(team):
    owner = sign_in(OWNER)
    run(owner, new_campaign(owner))
    acme = ws(owner.post("/api/workspaces", json={"name": "Acme"}).json()["id"])
    run(owner, new_campaign(owner, acme), acme)
    assert len(tick()) == 2


def test_someone_who_ran_campaigns_before_this_feature_gets_nothing(team):
    owner = sign_in(OWNER)
    campaign = new_campaign(owner)
    run(owner, campaign)
    with store().connect(write=True) as connection:
        connection.execute("DELETE FROM first_runs")
    run(owner, campaign)
    assert tick() == []


def test_a_cancelled_run_leaves_the_email_for_the_next_one(team):
    owner = sign_in(OWNER)
    campaign = new_campaign(owner)
    started = run(owner, campaign)
    with store().connect(write=True) as connection:
        cancelled = store().read_run(connection, started["id"])
        cancelled.status = "cancelled"
        store().write_run(connection, cancelled)
    assert tick() == []
    run(owner, campaign)
    assert len(tick()) == 1


def test_a_failed_run_says_so(team):
    owner = sign_in(OWNER)
    started = run(owner, new_campaign(owner))
    with store().connect(write=True) as connection:
        failed = store().read_run(connection, started["id"])
        failed.status = "failed"
        store().write_run(connection, failed)
    [message] = tick()
    assert "could not finish" in message.get_content() and "#activity" in message.get_content()


def test_nothing_is_sent_while_the_run_is_going(team):
    owner = sign_in(OWNER)
    started = run(owner, new_campaign(owner))
    with store().connect(write=True) as connection:
        going = store().read_run(connection, started["id"])
        going.status = "running"
        store().write_run(connection, going)
    assert tick() == []


def test_a_removed_member_does_not_hear_about_their_run(team):
    owner = sign_in(OWNER)
    ana = join(owner, ANA)
    run(ana, new_campaign(ana))
    assert owner.delete(f"/api/workspaces/default/members/{member_id(owner, ANA)}").status_code == 204
    assert tick() == []


def test_a_key_starts_runs_for_nobody(team):
    owner = sign_in(OWNER)
    key = owner.post("/api/workspaces/default/keys", json={"name": "n8n", "role": "member"}).json()["key"]
    script, headers = person(), {"Authorization": "Bearer " + key}
    run(script, new_campaign(script, headers), headers)
    assert tick() == []


def test_a_run_is_not_harmed_when_the_email_cannot_be_noted(team, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("locked")

    owner = sign_in(OWNER)
    monkeypatch.setattr(Store, "note_first_run", broken)
    started = run(owner, new_campaign(owner))
    assert owner.get(f"/api/runs/{started['id']}").json()["status"] == "completed"


# ---- The weekly digest ------------------------------------------------------------------------------

def test_the_digest_is_off_until_someone_turns_it_on(team):
    owner = sign_in(OWNER)
    assert owner.get("/api/me/digest").json() == {"weekly": False, "next_at": None}
    change(new_campaign(owner)["id"])
    assert tick(WEEK) == []
    on = digest(owner)
    assert on["weekly"] and datetime.fromisoformat(on["next_at"]).weekday() == 0
    assert digest(owner) == on
    assert digest(owner, False) == {"weekly": False, "next_at": None}


def test_the_next_digest_is_the_coming_monday():
    monday = datetime(2026, 12, 28, 8, tzinfo=UTC)
    assert updates.next_monday(datetime(2026, 12, 25, 23, 59, tzinfo=UTC)) == monday
    assert updates.next_monday(datetime(2026, 12, 28, 7, 59, tzinfo=UTC)) == monday
    assert updates.next_monday(monday) == monday + WEEK


def test_a_digest_lists_changes_once(team):
    owner = sign_in(OWNER)
    campaign = new_campaign(owner)
    digest(owner)
    change(campaign["id"])
    change(campaign["id"], kind="new_source", category="Hiring")
    assert tick() == []  # Not Monday yet.
    [message] = tick(WEEK)
    text = message.get_content()
    assert "2 changes" in message["Subject"]
    assert "Northwind (sample data)" in text and "new signal: AI infrastructure" in text and "new source: Hiring" in text
    waiting = sum(len(item["drafts"]) for item in owner.get("/api/review").json())
    assert f"Drafts waiting for review: {waiting}" in text and "Live runs used this month: 0" in text
    assert tick(WEEK) == [] and tick(2 * WEEK) == []


def test_nothing_changed_sends_nothing(team):
    owner = sign_in(OWNER)
    run(owner, new_campaign(owner))
    digest(owner)
    tick()
    assert tick(WEEK) == []


def test_changes_from_before_turning_it_on_are_not_news(team):
    owner = sign_in(OWNER)
    change(new_campaign(owner)["id"])
    digest(owner)
    assert tick(WEEK) == []


def test_a_digest_covers_only_the_workspaces_a_person_is_in_when_it_is_sent(team):
    owner = sign_in(OWNER)
    acme = owner.post("/api/workspaces", json={"name": "Acme"}).json()["id"]
    beta = owner.post("/api/workspaces", json={"name": "Beta"}).json()["id"]
    client = join(owner, "client@acme.example", "viewer", acme)
    leaver = join(owner, ANA, "member", acme)
    digest(client)
    digest(leaver)
    digest(owner)
    change(new_campaign(owner, ws(acme))["id"], "Acme target")
    change(new_campaign(owner, ws(beta))["id"], "Beta target")
    assert owner.delete(f"/api/workspaces/{acme}/members/{member_id(owner, ANA, acme)}").status_code == 204
    tick(WEEK)
    assert mail_to(ANA) == []
    [seen] = mail_to("client@acme.example")
    assert "Acme target" in seen.get_content() and "Beta" not in seen.get_content()
    [full] = mail_to(OWNER)
    assert "Acme target" in full.get_content() and "Beta target" in full.get_content()
    assert "No changes in your other workspace." in full.get_content()


def test_a_suspended_company_gets_no_email(service):
    ana = register(ANA)
    workspace = ana.get("/api/workspaces").json()[0]["id"]
    from signalops.main import app

    db = app.state.workflow.store
    created = db.create_campaign(updates_campaign(), workspace_id=workspace)
    digest(ana)
    change_in(db, created.id)
    company = db.companies()[0].id
    db.change_company(company, CompanyChange(status="suspended"), "op")
    FakeSMTP.sent.clear()
    updates.tick(app.state.accounts, datetime.now(UTC) + WEEK)
    assert FakeSMTP.sent == []


def updates_campaign():
    from signalops.models import CampaignInput

    return CampaignInput(name="First", mode="live", urls=["https://target.example/"])


def change_in(db, campaign_id):
    alert = Alert(id=str(uuid4()), campaign_id=campaign_id, run_id="r", account_id="a", account_name="N", account_domain="x.example",
                  signal_id="s", category="Hiring", kind="new_signal", evidence_ids=["e"], explanation="x",
                  created_at=datetime.now(UTC).isoformat(timespec="milliseconds"))
    with db.connect(write=True) as connection:
        db.write_alerts(connection, [alert])


def test_a_crash_while_sending_never_repeats_an_email(team, monkeypatch):
    owner = sign_in(OWNER)
    campaign = new_campaign(owner)
    run(owner, campaign)
    digest(owner)
    change(campaign["id"])

    def crash(*_, **__):
        raise RuntimeError("the process died")

    from signalops.mailer import Mailer

    with monkeypatch.context() as patch:
        patch.setattr(Mailer, "send", crash)
        tick(WEEK)
    assert tick(WEEK) == [] and tick(2 * WEEK) == []


def test_a_digest_the_mail_server_refused_is_covered_by_the_next_one(team, monkeypatch):
    owner = sign_in(OWNER)
    digest(owner)
    change(new_campaign(owner)["id"])
    monkeypatch.setattr(FakeSMTP, "broken", True)
    assert tick(WEEK) == []
    monkeypatch.setattr(FakeSMTP, "broken", False)
    assert tick(WEEK) == []
    [message] = tick(2 * WEEK)
    assert "Northwind" in message.get_content()


def test_one_persons_trouble_does_not_stop_the_others(team, monkeypatch):
    owner = sign_in(OWNER)
    ana = join(owner, ANA)
    digest(owner)
    digest(ana)
    change(new_campaign(owner)["id"])
    from signalops.mailer import Mailer

    real = Mailer.send

    def flaky(self, to, *args, **kwargs):
        if to == OWNER:
            raise RuntimeError("no")
        return real(self, to, *args, **kwargs)

    monkeypatch.setattr(Mailer, "send", flaky)
    assert [item["To"] for item in tick(WEEK)] == [ANA]


@pytest.mark.parametrize("name", ["Pay at evil.example", "https://evil.example", "evil\u200b.example/login", "evil\uff0eexample", "evil\u3002example"])
def test_names_never_become_links(team, name):
    owner = sign_in(OWNER)
    acme = owner.post("/api/workspaces", json={"name": name}).json()["id"]
    campaign = new_campaign(owner, ws(acme), name)
    run(owner, campaign, ws(acme))
    digest(owner)
    change(campaign["id"], name)
    messages = tick(WEEK)
    assert len(messages) == 2
    for message in messages:
        assert "evil" not in message.get_content() + message["Subject"]
        assert all(link.startswith(ORIGIN) for link in re.findall(r"https?://\S+", message.get_content()))


def test_a_long_list_is_cut_short(team):
    owner = sign_in(OWNER)
    campaign = new_campaign(owner)
    digest(owner)
    for index in range(updates.MAX_COMPANIES + 3):
        change(campaign["id"], f"Company {index}")
    [message] = tick(WEEK)
    assert "and 3 more companies" in message.get_content()


# ---- Unsubscribing -----------------------------------------------------------------------------------

@pytest.fixture
def digested(team):
    owner = sign_in(OWNER)
    digest(owner)
    change(new_campaign(owner)["id"])
    [message] = tick(WEEK)
    return owner, message


def test_the_link_needs_a_click_and_works_signed_out(digested):
    owner, message = digested
    path, visitor = unsubscribe_path(message), person()
    page = visitor.get(path)
    assert page.status_code == 200 and '<form method="post">' in page.text and "no-store" in page.headers["cache-control"]
    assert owner.get("/api/me/digest").json()["weekly"] is True  # Opening it, as a scanner does, changes nothing.
    done = visitor.post(path)
    assert done.status_code == 200 and "is off" in done.text
    assert owner.get("/api/me/digest").json()["weekly"] is False
    assert visitor.post(path).status_code == 200  # A second click is not an error.
    assert visitor.get("/api/campaigns").status_code == 401  # The link signs nobody in.


def test_a_wrong_token_changes_nothing(digested):
    owner, _ = digested
    for path in ("/unsubscribe?token=wrong", "/unsubscribe"):
        assert person().post(path).status_code == 404
    assert owner.get("/api/me/digest").json()["weekly"] is True


def test_mail_apps_can_offer_their_own_button(digested):
    owner, message = digested
    sent = message_from_bytes(message.as_bytes(), policy=policy.SMTP)
    raw = message.as_bytes().decode()
    assert f"List-Unsubscribe: <{ORIGIN}{unsubscribe_path(message)}>" in raw  # Whole, not encoded or folded.
    assert sent["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    answer = person().post(unsubscribe_path(message), content="List-Unsubscribe=One-Click", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert answer.status_code == 200
    assert owner.get("/api/me/digest").json()["weekly"] is False


def test_only_a_hash_of_the_token_is_stored(digested):
    _, message = digested
    token = unsubscribe_path(message).split("=")[1]
    with store().connect() as connection:
        rows = [tuple(row) for row in connection.execute("SELECT * FROM unsubscribe_links")]
    assert len(rows) == 1 and token not in str(rows)


def test_deleting_an_account_ends_its_digest(team):
    owner = sign_in(OWNER)
    ana = join(owner, ANA)
    digest(ana)
    change(new_campaign(owner)["id"])
    assert ana.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204
    assert tick(WEEK) == []


def test_without_accounts_there_is_nothing_to_choose(client):
    assert client.get("/unsubscribe?token=x").status_code == 404
    assert client.post("/unsubscribe?token=x").status_code == 404
    assert client.get("/api/me/digest").status_code in (401, 404)


def test_the_servers_loop_sends_without_waiting_for_the_mail_server(team, monkeypatch):
    """The loop starts mail in its own thread, and never two at once."""
    import asyncio
    import threading
    from types import SimpleNamespace

    from signalops import main, monitor

    release, calls, ticks = threading.Event(), [], []
    monkeypatch.setattr(monitor, "tick_seconds", lambda: 0.01)
    monkeypatch.setattr(monitor, "tick", lambda workflow: ticks.append(1) or [])
    monkeypatch.setattr(main, "upkeep", lambda accounts: (calls.append(1), release.wait(5)))

    async def watch():
        task = asyncio.create_task(main.watch_loop(SimpleNamespace(store=service().store), service()))
        while len(ticks) < 5:
            await asyncio.sleep(0.01)
        release.set()
        task.cancel()

    asyncio.run(watch())
    assert len(calls) == 1
