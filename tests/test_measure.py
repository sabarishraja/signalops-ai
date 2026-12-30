"""How the service is doing: counted in memory, added up by day, shown to the operator only."""

import sqlite3
import threading
from datetime import UTC, datetime, timedelta

import pytest

from signalops import main, measure
from signalops.models import Run, now
from signalops.store import Store
from tests.people import OWNER, person, sign_in
from tests.test_guard import flow, made, ready, run  # noqa: F401

TODAY = datetime(2026, 12, 30, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def empty():
    measure.reset()
    yield
    measure.reset()


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path / "m.sqlite3")
    found.initialize()
    measure.reset()  # Opening it waited for the database too.
    return found


def shown(store, time=TODAY):
    return {item.name: item for item in measure.report(store, time)}


def test_most_within_is_the_edge_of_the_bucket(store):
    for ms in [40] * 95 + [900] * 5:
        measure.observe("page", ms)
    measure.flush(store, TODAY)
    assert (shown(store)["page"].count, shown(store)["page"].most_within_ms) == (100, 50)
    for _ in range(5):
        measure.observe("page", 900)
    measure.flush(store, TODAY)
    assert (shown(store)["page"].count, shown(store)["page"].most_within_ms) == (105, 1000)


def test_longer_than_every_bucket_has_no_edge(store):
    measure.observe("run", 10**9)
    measure.flush(store, TODAY)
    assert shown(store)["run"].count == 1 and shown(store)["run"].most_within_ms is None


def test_seven_days_are_shown_and_old_rows_go(store):
    for days in (0, 6, 7, 401):
        measure.count("error")
        measure.flush(store, TODAY - timedelta(days=days))
    measure.flush(store, TODAY)
    assert shown(store)["error"].count == 2
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM measures WHERE name='error'").fetchone()[0] == 3


def test_what_is_not_saved_yet_is_shown_too(store):
    measure.count("error")
    measure.flush(store, TODAY)
    measure.count("error")
    assert shown(store)["error"].count == 2


def test_a_failed_save_keeps_the_counts(store, tmp_path):
    measure.count("error")
    with pytest.raises(sqlite3.Error):
        measure.flush(Store(tmp_path), TODAY)
    measure.flush(store, TODAY)
    assert shown(store)["error"].count == 1


def test_when_they_cannot_be_saved_the_alerts_still_run(monkeypatch, tmp_path):
    from types import SimpleNamespace

    called = []
    monkeypatch.setattr(main.operator_alerts, "tick", lambda *_, **__: called.append("alerts"))
    monkeypatch.setattr(main.offsite, "tick", lambda store: called.append("offsite"))
    main.service_upkeep(SimpleNamespace(store=Store(tmp_path), daily_limit=None, budget=None), SimpleNamespace(config=None))
    assert called == ["alerts", "offsite"]


def test_nothing_measured_says_so(store):
    assert all(item.count == 0 and item.most_within_ms is None for item in measure.report(store, TODAY))


def test_many_threads_lose_nothing(store):
    threads = [threading.Thread(target=lambda: [measure.count("error") for _ in range(500)]) for _ in range(8)]
    [item.start() for item in threads]
    [item.join() for item in threads]
    measure.flush(store, TODAY)
    assert shown(store)["error"].count == 4000


def test_a_write_that_waits_is_measured(store):
    held, release = threading.Event(), threading.Event()

    def hold():
        with store.connect(write=True):
            held.set()
            release.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    held.wait(5)
    threading.Timer(0.3, release.set).start()
    with store.connect(write=True):
        pass
    holder.join()
    assert shown(store)["write_wait"].count == 2 and shown(store)["write_wait"].most_within_ms >= 250


def test_a_run_cut_off_by_a_restart_is_counted(store):
    from signalops.models import CampaignInput

    campaign = store.create_campaign(CampaignInput(name="A"))
    with store.connect(write=True) as connection:
        store.write_run(connection, Run(id="r", campaign_id=campaign.id, status="running", started_at=now()))
    store.initialize()
    measure.flush(store, TODAY)
    assert shown(store)["cut"].count == 1


def test_reading_requests_are_measured_and_probes_are_not(service, flow):  # noqa: F811
    measure.reset()
    client = person()
    for path in ("/", "/api/session", "/api/health", "/api/ready", "/static/home.css"):
        client.get(path)
    client.post("/api/auth/request", json={"email": "a@b.example"})
    assert measure.waiting() == {"page": 2} | {key: value for key, value in measure.waiting().items() if key != "page"}
    flow.busy = 1
    client.get("/")
    assert measure.waiting()["page_busy"] == 1


def test_an_unexpected_failure_is_counted(service, flow, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    from tests.people import ORIGIN

    def broken(*args):
        raise RuntimeError("no")

    monkeypatch.setattr(flow.store, "suspended_companies", broken)
    measure.reset()
    ana = ready()
    quiet = TestClient(main.app, base_url=ORIGIN, raise_server_exceptions=False, cookies=ana.cookies)
    assert quiet.get("/api/session").status_code == 500
    assert measure.waiting()["error"] == 1


def test_a_run_and_its_wait_are_measured(service, flow):  # noqa: F811
    ana = ready()
    measure.reset()
    run(ana, made(ana))
    assert (measure.waiting()["queue_wait"], measure.waiting()["run"], flow.busy) == (1, 1, 0)


def test_only_the_operator_sees_it(service, flow):  # noqa: F811
    ana = ready()
    ana.get("/app")
    assert ana.get("/api/operator/health").status_code == 403
    assert person().get("/api/operator/health").status_code == 401
    answer = sign_in(OWNER).get("/api/operator/health").json()
    assert [item["name"] for item in answer] == ["page", "page_busy", "write_wait", "queue_wait", "run", "error", "cut"]
    assert answer[0]["count"] > 0
