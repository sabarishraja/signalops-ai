"""The service guard: a daily cap for the whole server, suspension that stops work, a queue that survives a restart, and
a monthly allowance that closing an account does not reset."""

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from signalops import monitor, store as storage
from signalops.models import CompanyChange, now
from signalops.providers import LiveResearch
from signalops.store import SERVICE, Store
from signalops.workflow import COMPANY_ACTIVE_RUNS, BudgetReached, ServiceFull, SiteBusy
from tests.people import ORIGIN, OWNER, invite, mail_to, person, register, service_env, sign_in, token_in
from tests.test_companies import campaign, companies, home, profile, run

ANA, BO = "ana@acme.example", "bo@beta.example"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], ["No network in tests."]))


@pytest.fixture
def flow(service):
    from signalops.main import app

    return app.state.workflow


def ready(email=ANA, name="Acme", website="acme.example"):
    client = register(email, name, website)
    assert profile(client).status_code == 201
    return client


def made(client, name="First"):
    return campaign(client, name=name).json()["id"]


def today(flow):
    with flow.store.connect() as connection:
        return flow.store.usage(connection, now()[:10], SERVICE)


def used(operator, name="Acme"):
    return companies(operator)[name]["runs_used"]


def change(operator, name="Acme", **values):
    response = operator.patch(f"/api/operator/companies/{companies(operator)[name]['id']}", json=values)
    assert response.status_code == 200, response.text


def close(client, email):
    return client.request("DELETE", "/api/me", json={"email": email})


# ---- The daily cap -------------------------------------------------------------------------------

def test_the_daily_cap_covers_every_company_and_gives_the_run_back(service, flow):
    ana, bo, operator = ready(), ready(BO, "Beta", "beta.example"), sign_in(OWNER)
    flow.daily_limit = 1
    assert run(ana, made(ana)).status_code == 202
    refused = run(bo, made(bo))
    assert refused.status_code == 429
    message = refused.json()["detail"]
    assert "today" in message and "did not use" in message
    assert not any(character.isdigit() for character in message.replace("00:00 UTC", ""))
    assert "compan" not in message.lower() and "customer" not in message.lower()
    assert (used(operator), used(operator, "Beta"), today(flow)) == (1, 0, 1)


def test_the_companys_own_limit_is_named_first(service, flow):
    ana, operator = ready(), sign_in(OWNER)
    change(operator, run_limit=0)
    flow.daily_limit = 0
    assert "for your company" in run(ana, made(ana)).json()["detail"]


def test_a_cap_of_zero_pauses_live_research(monkeypatch, tmp_path):
    from signalops.main import app

    service_env(monkeypatch, tmp_path, SIGNALOPS_SERVICE_DAILY_RUNS="0")
    with TestClient(app, base_url=ORIGIN):
        ana = ready()
        refused = run(ana, made(ana))
        assert refused.status_code == 429 and "paused" in refused.json()["detail"]
        assert sign_in(OWNER).get("/api/operator/service").json() == {"runs_today": 0, "daily_limit": 0, "month_cost": 0, "month_budget": None}


def test_a_failed_action_returns_both_runs(service, flow, monkeypatch):
    from signalops import profiles

    def broken(website, model):
        raise profiles.ModelUnavailable("down")

    ana, operator = ready(), sign_in(OWNER)
    flow.model = object()
    monkeypatch.setattr(profiles, "generate_profile", broken)
    assert ana.post("/api/sellers/generate", json={"website": "https://acme.example"}).status_code == 502
    assert (used(operator), today(flow)) == (0, 0)


def test_a_scheduled_check_tries_again_in_an_hour(service, flow):
    ana = ready()
    item = made(ana)
    ana.put(f"/api/campaigns/{item}/watch", json={"interval_hours": 168})
    flow.daily_limit = 0
    later = datetime.now(UTC) + timedelta(days=8)
    assert monitor.tick(flow, later) == []
    [watch] = ana.get("/api/watches").json()
    assert watch["skipped_at"] is None  # That notice says the workspace used up its month.
    assert later < datetime.fromisoformat(watch["next_at"]) <= later + timedelta(hours=1)
    flow.daily_limit = 5
    assert len(monitor.tick(flow, later + timedelta(hours=1))) == 1


def test_only_the_operator_sees_the_servers_use(service, flow):
    ana = ready()
    run(ana, made(ana))
    assert ana.get("/api/operator/service").status_code == 403
    assert person().get("/api/operator/service").status_code == 401
    assert sign_in(OWNER).get("/api/operator/service").json() == {"runs_today": 1, "daily_limit": 20, "month_cost": 0, "month_budget": None}


def test_other_modes_have_no_daily_cap(team):
    from signalops.main import app

    assert app.state.workflow.daily_limit is None


# ---- Suspension ----------------------------------------------------------------------------------

def test_suspending_cancels_the_queue_and_returns_its_runs(service, flow):
    ana, bo, operator = ready(), ready(BO, "Beta", "beta.example"), sign_in(OWNER)
    waiting = [flow.enqueue(made(ana, f"C{number}")).id for number in range(3)]
    other = flow.enqueue(made(bo)).id
    with flow.store.connect(write=True) as connection:  # One of them is in progress.
        started = flow.store.read_run(connection, waiting[0])
        started.status = "running"
        flow.store.write_run(connection, started)
    change(operator, status="suspended")
    runs = [flow.store.run(item) for item in waiting]
    assert [item.status for item in runs] == ["running", "cancelled", "cancelled"]
    assert runs[0].cancellation_requested and runs[1].finished_at
    assert (used(operator), used(operator, "Beta"), today(flow)) == (1, 1, 2)
    assert flow.store.run(other).status == "queued"
    change(operator, status="suspended")  # Again changes nothing.
    assert (used(operator), today(flow)) == (1, 2)
    change(operator, status="active")
    assert ana.post(f"/api/runs/{waiting[1]}/retry").status_code == 202
    assert used(operator) == 2


def test_a_run_is_returned_to_the_day_it_was_charged(service, flow):
    ana, operator = ready(), sign_in(OWNER)
    queued = flow.enqueue(made(ana)).id
    workspace = home(ana)["id"]
    with flow.store.connect(write=True) as connection:  # It has waited since last month.
        connection.execute("UPDATE runs SET charged_on='2020-01-31' WHERE id=?", (queued,))
        connection.execute("INSERT INTO usage VALUES ('2020-01-31', ?, 4)", (SERVICE,))
        connection.execute("INSERT INTO live_usage VALUES (?, '2020-01', 4)", (workspace,))
    change(operator, status="suspended")
    assert (used(operator), today(flow)) == (1, 1)
    with flow.store.connect() as connection:
        assert flow.store.usage(connection, "2020-01-31", SERVICE) == 3
        assert connection.execute("SELECT count FROM live_usage WHERE month='2020-01'").fetchone()[0] == 3


def test_a_running_run_stops_at_the_next_stage(service, flow, monkeypatch):
    ana, operator = ready(), sign_in(OWNER)
    inside, release = threading.Event(), threading.Event()

    def research(self, account):
        inside.set()
        assert release.wait(10)
        return [], []

    monkeypatch.setattr(LiveResearch, "research", research)
    started = flow.enqueue(made(ana)).id
    with ThreadPoolExecutor(1) as pool:
        working = pool.submit(flow.execute, started)
        assert inside.wait(10)
        change(operator, status="suspended")
        release.set()
        working.result(20)
    ended = flow.store.run(started)
    assert ended.status == "cancelled"
    assert [item.name for item in ended.steps][-1] == "Company Research"
    assert used(operator) == 1  # It had started, so it was spent.


# ---- Restarts ------------------------------------------------------------------------------------

def settled(flow, run_ids, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        runs = [flow.store.run(item) for item in run_ids]
        if all(item.status not in ("queued", "running") for item in runs):
            return runs
        time.sleep(0.05)
    raise AssertionError([item.status for item in runs])


def test_queued_runs_survive_a_restart_and_are_charged_once(monkeypatch, tmp_path):
    from signalops.main import app

    service_env(monkeypatch, tmp_path, SIGNALOPS_MAX_CONCURRENT_RUNS="1")
    with TestClient(app, base_url=ORIGIN):
        ana, first = ready(), app.state.workflow
        waiting = [first.enqueue(made(ana, f"C{number}")).id for number in range(3)]
        with first.store.connect(write=True) as connection:
            interrupted = first.store.read_run(connection, waiting[0])
            interrupted.status = "running"
            first.store.write_run(connection, interrupted)
    first.execute(waiting[1])
    assert first.store.run(waiting[1]).status == "queued"  # A server that is stopping starts nothing.
    with TestClient(app, base_url=ORIGIN):
        flow = app.state.workflow
        runs = settled(flow, waiting)
        assert runs[0].status == "failed" and not runs[0].steps
        assert all(item.steps for item in runs[1:])  # They ran.
        assert today(flow) == 3 and used(sign_in(OWNER)) == 3


def test_other_modes_still_fail_queued_runs_at_start(monkeypatch, tmp_path):
    from signalops.main import app

    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "plain.sqlite3"))
    with TestClient(app) as client:
        item = client.post("/api/campaigns", json={"name": "Offline", "mode": "demo"}).json()["id"]
        queued = app.state.workflow.enqueue(item).id
    with TestClient(app):
        assert app.state.workflow.store.run(queued).status == "failed"


def test_a_run_cancelled_before_it_starts_does_not_strand_the_rest(service, flow):
    ana, bo, operator = ready(), ready(BO, "Beta", "beta.example"), sign_in(OWNER)
    gone, waiting = flow.enqueue(made(ana)).id, flow.enqueue(made(bo)).id
    change(operator, status="suspended")
    flow.drain()
    assert flow.store.run(gone).status == "cancelled" and flow.store.run(gone).steps == []
    assert flow.store.run(waiting).status not in ("queued", "running")


# ---- Closing an account --------------------------------------------------------------------------

def spent(client, count):
    for number in range(count):
        assert run(client, made(client, f"C{number}")).status_code == 202


@pytest.mark.parametrize("email,website", [(ANA, "acme.example"), (ANA, "other.example"), ("new@mail.example", "www.acme.example")])
def test_registering_again_does_not_reset_the_month(service, monkeypatch, email, website):
    ana, operator = ready(), sign_in(OWNER)
    spent(ana, 2)
    assert close(ana, ANA).status_code == 204
    register(email, "Again", website)
    assert used(operator, "Again") == 2
    monkeypatch.setattr(storage, "month", lambda: "2090-01")
    assert used(operator, "Again") == 0


def test_a_lowered_limit_and_a_suspension_carry_over(service):
    ana, bo, operator = ready(), ready(BO, "Beta", "beta.example"), sign_in(OWNER)
    change(operator, run_limit=3)
    spent(ana, 1)
    close(ana, ANA)
    register(ANA)
    assert used(operator) == 23  # Two were left, and a new company has 25.
    change(operator, "Beta", status="suspended")
    assert close(bo, BO).status_code == 204
    register(BO, "Beta", "beta.example")
    assert used(operator, "Beta") == 25


def test_the_allowance_moves_and_is_not_copied(service):
    ana, operator = ready(), sign_in(OWNER)
    spent(ana, 2)
    close(ana, ANA)
    again = register(ANA, "By address", "other.example")
    register("cy@mail.example", "By domain", "acme.example")
    assert (used(operator, "By address"), used(operator, "By domain")) == (2, 25)
    close(again, ANA)  # What was not used is still there.
    register(ANA, "Third", "third.example")
    assert used(operator, "Third") == 2


def test_leaving_a_company_that_goes_on_takes_nothing_along(service):
    ana, operator = ready(), sign_in(OWNER)
    invite(ana, BO, "owner", home(ana)["id"])
    assert person().post("/api/auth/verify", json={"token": token_in(mail_to(BO)[-1])}).status_code == 200
    assert close(ana, ANA).status_code == 204
    register(ANA, "Again", "acme.example")
    assert (used(operator), used(operator, "Again")) == (0, 25)


def test_what_is_kept_names_nobody_and_goes_after_the_month(service, flow, monkeypatch):
    ana = ready()
    close(ana, ANA)
    with flow.store.connect() as connection:
        rows = [tuple(row) for row in connection.execute("SELECT * FROM closed_allowances")]
    assert len(rows) == 2 and "acme" not in str(rows) and "ana" not in str(rows)
    flow.store.forget_allowances()
    with flow.store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM closed_allowances").fetchone()[0] == 2
    monkeypatch.setattr(storage, "month", lambda: "2090-01")
    flow.store.forget_allowances()
    with flow.store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM closed_allowances").fetchone()[0] == 0
    page = person().get("/privacy").text
    assert "scrambled" in page and "live runs were left" in page


# ---- Races ---------------------------------------------------------------------------------------

def together(tasks):
    """Run every task at the same moment, each in its own thread."""
    gate = threading.Barrier(len(tasks))

    def go(task):
        gate.wait(10)
        return task()

    with ThreadPoolExecutor(len(tasks)) as pool:
        return [item.result(60) for item in [pool.submit(go, task) for task in tasks]]


def attempt(flow, item):
    try:
        return flow.enqueue(item).id
    except (BudgetReached, ServiceFull, SiteBusy) as exc:
        return type(exc)


def test_many_starts_at_once_keep_every_limit(service, flow, monkeypatch):
    """Five companies, four starts each: at most three active a company, one of them allowed one run, seven a day."""
    lock, active, peak = threading.Lock(), set(), []

    def research(self, account):
        with lock:
            active.add(account.campaign_id)
            peak.append(len(active))
        time.sleep(0.02)
        with lock:
            active.discard(account.campaign_id)
        return [], []

    monkeypatch.setattr(LiveResearch, "research", research)
    operator, items = sign_in(OWNER), {}
    for number in range(5):
        client = ready(f"p{number}@c{number}.example", f"Co{number}", f"c{number}.example")
        items[f"Co{number}"] = [made(client, f"C{index}") for index in range(4)]
    change(operator, "Co0", run_limit=1)
    flow.daily_limit, flow.max_concurrent = 7, 2

    results = together([lambda item=item: attempt(flow, item) for group in items.values() for item in group])
    started = [item for item in results if isinstance(item, str)]
    assert len(started) == 7 == today(flow)
    counts = {name: company["runs_used"] for name, company in companies(operator).items()}
    assert sum(counts.values()) == 7 and counts["Co0"] <= 1 and max(counts.values()) <= COMPANY_ACTIVE_RUNS

    together([lambda item=item: flow.execute(item) for item in started])
    assert all(flow.store.run(item).status not in ("queued", "running") for item in started)
    assert len(peak) == 7 and max(peak) <= 2


def test_one_company_cannot_race_past_its_limits(service, flow):
    ana, operator = ready(), sign_in(OWNER)
    items = [made(ana, f"C{number}") for number in range(8)]
    results = together([lambda item=item: attempt(flow, item) for item in items])
    assert sum(isinstance(item, str) for item in results) == COMPANY_ACTIVE_RUNS == used(operator)
    for item in results:
        if isinstance(item, str):
            flow.execute(item)
    change(operator, run_limit=5)
    results = together([lambda item=item: attempt(flow, item) for item in items])
    assert sum(isinstance(item, str) for item in results) == 2 and used(operator) == 5


def test_suspending_while_runs_start_leaves_none_waiting_and_an_exact_count(service, flow):
    ana, operator = ready(), sign_in(OWNER)
    items = [made(ana, f"C{number}") for number in range(6)]
    company = companies(operator)["Acme"]["id"]

    def start(item):
        started = attempt(flow, item)
        if isinstance(started, str):
            flow.execute(started)

    together([lambda item=item: start(item) for item in items]
             + [lambda: flow.store.change_company(company, CompanyChange(status="suspended"), "operator")])
    runs = flow.store.runs()
    assert not [item for item in runs if item.status in ("queued", "running")]
    # Only runs that began before the suspension stay charged. A run claimed and stopped at once counts as begun.
    begun = [item for item in runs if item.steps]
    assert len(begun) <= used(operator) == today(flow) <= len(runs)


# ---- Upgrades ------------------------------------------------------------------------------------

def test_older_databases_gain_the_new_column(tmp_path):
    path = tmp_path / "old.sqlite3"
    Store(path).initialize()
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE runs DROP COLUMN charged_on")
        connection.execute("DROP TABLE closed_allowances")
        connection.execute("PRAGMA user_version=0")  # From before versions had numbers.
    Store(path).initialize()
    Store(path).initialize()
    with sqlite3.connect(path) as connection:
        assert "charged_on" in {row[1] for row in connection.execute("PRAGMA table_info(runs)")}
        assert connection.execute("SELECT COUNT(*) FROM closed_allowances").fetchone()[0] == 0
