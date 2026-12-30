"""The readiness check: is the database writable, is there disk left, and does the server's loop still run."""

import asyncio
import json
import shutil
import sqlite3
import time
from collections import namedtuple
from types import SimpleNamespace

import pytest

from signalops import health
from signalops.store import Store

GOOD = {"status": "ok", "database": "ok", "disk": "ok", "scheduler": "ok"}
Usage = namedtuple("Usage", "total used free")


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path / "ready.sqlite3")
    found.initialize()
    return found


def fill_disk(monkeypatch, free_mb):
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(10**12, 0, free_mb * 1024 * 1024))


def test_a_working_server_is_ready_and_says_nothing_more(client):
    response = client.get("/api/ready")
    assert response.status_code == 200 and response.json() == GOOD
    assert client.get("/api/health").json() == {"status": "ok", "product": "SignalOps AI"}


def test_it_answers_without_signing_in(team):
    assert team.get("/api/ready").json() == GOOD
    assert team.get("/api/settings").status_code == 401


def test_the_probe_is_exempt_from_the_host_check(client):
    assert client.get("/api/ready", headers={"Host": "172.19.44.201:8080"}).status_code == 200
    assert client.get("/api/ready/x", headers={"Host": "172.19.44.201:8080"}).status_code == 400


def test_the_write_is_rolled_back(store):
    assert asyncio.run(health.Readiness(store).check()) == GOOD
    with store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 0


def test_a_long_write_is_reported_within_two_seconds_and_clears(client, monkeypatch):
    monkeypatch.setattr(health, "CACHE_SECONDS", 0)
    path = client.app.state.workflow.store.path
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        response = client.get("/api/ready")
        assert time.monotonic() - started < 2.5  # Two seconds, and room for a busy computer.
        assert response.status_code == 503
        assert response.json() == GOOD | {"status": "failing", "database": "failing"}
        started = time.monotonic()
        assert client.get("/api/ready").status_code == 503  # The same check is still waiting: no second one, and no wait.
        assert time.monotonic() - started < 1
        assert client.get("/api/health").status_code == 200
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    until = time.monotonic() + 10
    while client.get("/api/ready").status_code != 200:
        assert time.monotonic() < until
        time.sleep(0.1)


def test_many_callers_share_one_check(store, monkeypatch):
    calls = []
    real = health.database_works
    monkeypatch.setattr(health, "database_works", lambda store: calls.append(1) or real(store))
    ready = health.Readiness(store)

    async def ask():
        return await asyncio.gather(*(ready.check() for _ in range(50))) + [await ready.check()]

    assert all(item == GOOD for item in asyncio.run(ask()))
    assert len(calls) == 1


def test_a_database_that_cannot_be_read_is_failing_and_its_error_stays_inside(client):
    client.app.state.readiness = health.Readiness(Store(client.app.state.workflow.store.path.parent / "no-such-folder" / "x.sqlite3"))
    response = client.get("/api/ready")
    assert response.status_code == 503 and response.json()["database"] == "failing"
    assert set(response.json().values()) <= {"ok", "failing"} and "no-such-folder" not in json.dumps(response.json())


@pytest.mark.parametrize("free,says", [(99, "failing"), (100, "ok")])
def test_the_disk_needs_100_megabytes(store, monkeypatch, free, says):
    fill_disk(monkeypatch, free)
    assert asyncio.run(health.Readiness(store).check()) == GOOD | {"disk": says, "status": says}


@pytest.mark.parametrize("tick,silent,says", [("60", 290, "ok"), ("60", 310, "failing"), ("5", 290, "ok"), ("600", 2900, "ok"), ("600", 3100, "failing")])
def test_the_loop_may_miss_five_ticks_and_at_least_five_minutes(store, monkeypatch, tick, silent, says):
    monkeypatch.setenv("SIGNALOPS_MONITOR_TICK", tick)
    ready = health.Readiness(store)
    assert asyncio.run(ready.check())["scheduler"] == "ok"
    ready.beaten_at -= silent
    assert asyncio.run(ready.check())["scheduler"] == says
    ready.beat()
    assert asyncio.run(ready.check())["scheduler"] == "ok"


def test_the_loop_reports_that_it_runs_even_when_its_work_fails(store, monkeypatch):
    from signalops import main, monitor

    def broken(workflow):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(monitor, "tick_seconds", lambda: 0.01)
    monkeypatch.setattr(monitor, "tick", broken)
    monkeypatch.setattr(main, "service_upkeep", lambda workflow, accounts: None)
    beats = []

    async def watch():
        accounts = SimpleNamespace(config=SimpleNamespace(enabled=False))
        task = asyncio.create_task(main.watch_loop(SimpleNamespace(store=store), accounts, lambda: beats.append(1)))
        while len(beats) < 3:
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(asyncio.wait_for(watch(), 10))


def test_the_service_loop_makes_the_off_site_copy_too(monkeypatch):
    """Also with accounts off: the public demo and staging have no other loop."""
    from signalops import main

    calls = []
    monkeypatch.setattr(main.operator_alerts, "tick", lambda *values, **_: calls.append("alerts"))
    monkeypatch.setattr(main.offsite, "tick", lambda store: calls.append("offsite"))
    main.service_upkeep(SimpleNamespace(store=None, daily_limit=None, budget=None), SimpleNamespace(config=None))
    assert calls == ["alerts", "offsite"]


def test_no_test_can_reach_the_real_backups():
    from signalops import offsite

    assert not offsite.configured() and len(offsite.missing()) == 5
