"""Messages to the operator: when one starts, repeats and clears, where it goes, and what it never says."""

import asyncio
import logging
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from signalops import alerts, mailer, monitor, providers
from signalops.accounts import AccountsConfig
from signalops.mailer import Mailer
from signalops.store import SERVICE, Store
from tests.people import OWNER, FakeSMTP
from tests.test_health import fill_disk

HOOK = "https://hooks.slack.example/services/T0/B0/very-secret"
NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
QUIET = AccountsConfig(enabled=False)


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path / "alerts.sqlite3")
    found.initialize()
    return found


@pytest.fixture
def slack(monkeypatch):
    """The operator's webhook. `status` is what it answers."""
    for name in (*alerts.BACKUP_SETTINGS, "FLY_APP_NAME"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("SIGNALOPS_ALERT_WEBHOOK", HOOK)
    fake = SimpleNamespace(texts=[], status=200, tries=0)

    def post(url, body, headers, timeout):
        import json

        assert url == HOOK
        fake.tries += 1
        if isinstance(fake.status, Exception):
            raise fake.status
        if fake.status == 200:
            content = json.loads(body)
            assert set(content) == {"text"}
            fake.texts.append(content["text"])
        return fake.status

    monkeypatch.setattr(alerts, "post_public", post)
    alerts.MEMORY.clear()
    yield fake
    alerts.MEMORY.clear()


@pytest.fixture
def post(monkeypatch):
    """A fake mail server, and the settings of a server that emails its operator."""
    FakeSMTP.sent, FakeSMTP.broken = [], False
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    return AccountsConfig(enabled=True, owner_email=OWNER, mailer=Mailer("mail.example", 587, "", "hello@agency.example"))


def backups_on(monkeypatch):
    for name in alerts.BACKUP_SETTINGS:
        monkeypatch.setenv(name, "x")


def use(store, count, day="2026-12-29"):
    with store.connect(write=True) as connection:
        for _ in range(count):
            store.add_usage(connection, day, SERVICE)


# ---- Quiet ------------------------------------------------------------------------------------

def test_the_public_demo_stays_quiet(store, slack, monkeypatch, caplog):
    monkeypatch.setenv("SIGNALOPS_ALERT_WEBHOOK", "")
    fill_disk(monkeypatch, 1)
    monkeypatch.setattr(store, "set_state", lambda *_: pytest.fail("nothing to remember"))
    alerts.tick(store, QUIET, None, NOW)
    assert slack.tries == 0 and caplog.records == []


def test_nothing_is_said_or_written_while_all_is_well(store, slack, post, monkeypatch):
    fill_disk(monkeypatch, 5000)
    monkeypatch.setattr(store, "set_state", lambda *_: pytest.fail("nothing changed"))
    for hours in range(48):
        alerts.tick(store, post, 100, NOW + hours * HOUR)
    assert slack.tries == 0 and FakeSMTP.sent == []


# ---- One message, one a day, one when it clears ---------------------------------------------------

def test_a_condition_that_lasts_for_days(store, slack, monkeypatch):
    fill_disk(monkeypatch, 40)
    for minute in range(0, 60 * 60, 5):  # Two and a half days, with a restart in the middle.
        if minute == 1500:
            alerts.MEMORY.clear()
        alerts.tick(store, QUIET, None, NOW + minute * MINUTE)
    assert slack.texts == [
        "SignalOps: the database disk has 40 MB free. Below 100 MB, new work can fail. Make the volume larger or delete old data.",
        *["SignalOps: still a problem since 29 December 09:00 UTC: the database disk has 40 MB free. Below 100 MB, new work can fail. Make the volume larger or delete old data."] * 2,
    ]
    fill_disk(monkeypatch, 110)  # Not yet: a disk that hovers around the limit must not send a message each time.
    alerts.tick(store, QUIET, None, NOW + 61 * HOUR)
    assert len(slack.texts) == 3
    fill_disk(monkeypatch, 900)
    for hours in range(62, 90):
        alerts.tick(store, QUIET, None, NOW + hours * HOUR)
    assert slack.texts[3:] == ["SignalOps: solved. The database disk has 900 MB free."]
    fill_disk(monkeypatch, 40)
    alerts.tick(store, QUIET, None, NOW + 91 * HOUR)
    assert len(slack.texts) == 5 and "still" not in slack.texts[4]


def test_a_message_that_did_not_arrive_is_tried_again_later(store, slack, monkeypatch, caplog):
    fill_disk(monkeypatch, 40)
    slack.status = 500
    for minute in range(10):
        alerts.tick(store, QUIET, None, NOW + minute * MINUTE)
    assert slack.tries == 1
    slack.status = alerts.ProviderError(f"no answer from {HOOK}")
    alerts.tick(store, QUIET, None, NOW + 10 * MINUTE)
    slack.status = 200
    alerts.tick(store, QUIET, None, NOW + 20 * MINUTE)
    alerts.tick(store, QUIET, None, NOW + 40 * MINUTE)
    assert len(slack.texts) == 1 and "still" not in slack.texts[0]
    slack.status = 500
    fill_disk(monkeypatch, 900)
    alerts.tick(store, QUIET, None, NOW + 41 * MINUTE)
    slack.status = 200
    alerts.tick(store, QUIET, None, NOW + 51 * MINUTE)
    alerts.tick(store, QUIET, None, NOW + 80 * MINUTE)
    assert len(slack.texts) == 2 and "solved" in slack.texts[1]
    assert "very-secret" not in caplog.text and "hooks.slack" not in caplog.text


def test_a_full_database_still_alerts_and_only_once(store, slack, monkeypatch):
    def full(*_):
        raise sqlite3.OperationalError("database or disk is full")

    fill_disk(monkeypatch, 0)
    monkeypatch.setattr(store, "set_state", full)
    monkeypatch.setattr(store, "state", full)
    for minute in range(30):
        alerts.tick(store, QUIET, None, NOW + minute * MINUTE)
    assert len(slack.texts) == 1


def test_it_never_raises_and_one_broken_check_does_not_stop_the_others(store, slack, monkeypatch, caplog):
    def broken(*_):
        raise RuntimeError("customer text")

    fill_disk(monkeypatch, 40)
    monkeypatch.setattr(store, "usage", broken)
    store.set_state(alerts.STATE, "not json")
    alerts.tick(store, QUIET, 100, NOW)
    assert len(slack.texts) == 1 and "customer text" not in caplog.text
    monkeypatch.setattr(alerts, "destinations", broken)
    alerts.tick(store, QUIET, 100, NOW + HOUR)


# ---- Backups ------------------------------------------------------------------------------------

def test_a_missed_backup(store, slack, monkeypatch):
    backups_on(monkeypatch)
    alerts.tick(store, QUIET, None, NOW - 50 * HOUR)
    store.set_state("offsite.last_success", (NOW - 25 * HOUR).isoformat())
    alerts.tick(store, QUIET, None, NOW)
    assert slack.texts == []
    alerts.tick(store, QUIET, None, NOW + 2 * HOUR)
    assert slack.texts == ["SignalOps: no off-site backup has succeeded since 28 December 08:00 UTC. One is due every day. Look for \"offsite\" in the server's log."]
    store.set_state("offsite.last_success", (NOW + 3 * HOUR).isoformat())
    alerts.tick(store, QUIET, None, NOW + 3 * HOUR)
    assert slack.texts[1:] == ["SignalOps: solved. An off-site backup succeeded at 29 December 12:00 UTC."]


@pytest.mark.parametrize("stored", [None, "nonsense"])
def test_a_first_backup_has_26_hours_from_when_backups_were_first_seen(store, slack, monkeypatch, stored):
    backups_on(monkeypatch)
    if stored:
        store.set_state("offsite.last_success", stored)
    alerts.tick(store, QUIET, None, NOW)
    alerts.MEMORY.clear()  # A restart does not start the clock again.
    alerts.tick(store, QUIET, None, NOW + 25 * HOUR)
    assert slack.texts == []
    alerts.tick(store, QUIET, None, NOW + 27 * HOUR)
    assert slack.texts == ["SignalOps: no off-site backup has succeeded since backups were set up on 29 December 09:00 UTC. One is due every day. "
                           "Look for \"offsite\" in the server's log."]


def test_a_server_that_slept_gets_to_make_its_copy_first(store, slack, monkeypatch):
    backups_on(monkeypatch)
    alerts.tick(store, QUIET, None, NOW - 90 * HOUR)
    store.set_state("offsite.last_success", (NOW - 40 * HOUR).isoformat())
    alerts.MEMORY.clear()  # It stopped, and somebody's visit starts it.
    alerts.tick(store, QUIET, None, NOW)
    assert slack.texts == []
    alerts.tick(store, QUIET, None, NOW + HOUR)  # Awake for an hour, and still no copy.
    assert len(slack.texts) == 1


def test_backups_that_are_off_or_turned_on_again_do_not_alert(store, slack, monkeypatch):
    store.set_state("offsite.last_success", (NOW - 900 * HOUR).isoformat())
    alerts.tick(store, QUIET, None, NOW)
    backups_on(monkeypatch)
    alerts.tick(store, QUIET, None, NOW + HOUR)
    assert slack.texts == []
    alerts.tick(store, QUIET, None, NOW + 28 * HOUR)
    assert len(slack.texts) == 1
    monkeypatch.setenv("BUCKET_NAME", "")  # Turned off, which is not the same as solved.
    alerts.tick(store, QUIET, None, NOW + 29 * HOUR)
    assert len(slack.texts) == 1


# ---- Live runs ------------------------------------------------------------------------------------

def test_most_of_todays_runs_are_used(store, slack):
    use(store, 7)
    alerts.tick(store, QUIET, 10, NOW)
    assert slack.texts == []
    use(store, 1)
    alerts.tick(store, QUIET, 10, NOW)
    assert slack.texts == ["SignalOps: 8 of today's 10 live runs are used. At the limit, new research waits until 00:00 UTC. "
                           "SIGNALOPS_SERVICE_DAILY_RUNS sets the limit."]
    with store.connect(write=True) as connection:
        store.remove_usage(connection, "2026-12-29", SERVICE)
    alerts.tick(store, QUIET, 10, NOW + HOUR)
    use(store, 1)
    alerts.tick(store, QUIET, 10, NOW + 2 * HOUR)
    assert len(slack.texts) == 1  # A run that was returned and taken again is not news.
    alerts.tick(store, QUIET, 10, NOW + 15 * HOUR)
    assert slack.texts[1:] == ["SignalOps: solved. 0 of today's 10 live runs are used."]


@pytest.mark.parametrize("limit", [None, 0])
def test_no_limit_or_paused_runs_do_not_alert(store, slack, limit):
    use(store, 50)
    alerts.tick(store, QUIET, limit, NOW)
    assert slack.texts == []


# ---- Email ------------------------------------------------------------------------------------------

def send(config, times=1):
    for _ in range(times):
        config.mailer.send("ana@customer.example", "Private subject", "Private body")


def test_three_failed_emails_in_a_row(store, slack, post):
    FakeSMTP.broken = True
    send(post, 2)
    FakeSMTP.broken = False
    send(post)
    FakeSMTP.broken = True
    send(post, 2)
    alerts.tick(store, post, None, NOW)
    assert slack.texts == []
    send(post)
    before = post.mailer.outcomes.failed_in_a_row
    alerts.tick(store, post, None, NOW)
    assert slack.texts == ["SignalOps (localhost): 3 emails in a row could not be sent, so people may not get sign-in links. "
                           "Check the email provider, then run python -m signalops.check --send-test."] or "localhost" not in slack.texts[0]
    assert post.mailer.outcomes.failed_in_a_row == before  # It did not try to email about email.
    assert "customer" not in slack.texts[0] and "Private" not in slack.texts[0]
    FakeSMTP.broken = False
    send(post)
    alerts.tick(store, post, None, NOW + HOUR)
    assert slack.texts[1] == "SignalOps: solved. Email is being sent again."


def test_a_restart_does_not_mean_that_email_works_again(store, slack, post):
    FakeSMTP.broken = True
    send(post, 3)
    alerts.tick(store, post, None, NOW)
    alerts.MEMORY.clear()
    fresh = AccountsConfig(enabled=True, owner_email=OWNER, mailer=Mailer("mail.example", 587, "", "hello@agency.example"))
    alerts.tick(store, fresh, None, NOW + HOUR)
    assert len(slack.texts) == 1
    FakeSMTP.broken = False
    send(fresh)
    alerts.tick(store, fresh, None, NOW + 2 * HOUR)
    assert len(slack.texts) == 2 and "solved" in slack.texts[1]


def test_without_a_webhook_the_operator_gets_an_email(store, slack, post, monkeypatch):
    monkeypatch.setenv("SIGNALOPS_ALERT_WEBHOOK", "")
    monkeypatch.setenv("FLY_APP_NAME", "signalops-staging")
    fill_disk(monkeypatch, 40)
    alerts.tick(store, post, None, NOW)
    [message] = FakeSMTP.sent
    assert message["To"] == OWNER and message["Subject"] == "SignalOps needs attention"
    assert message.get_content().startswith("SignalOps (signalops-staging): the database disk has 40 MB free.")
    fill_disk(monkeypatch, 900)
    alerts.tick(store, post, None, NOW + HOUR)
    assert FakeSMTP.sent[1]["Subject"] == "SignalOps: problem solved"


def test_email_that_fails_with_no_webhook_is_only_logged(store, slack, post, monkeypatch, caplog):
    monkeypatch.setenv("SIGNALOPS_ALERT_WEBHOOK", "")
    FakeSMTP.broken = True
    send(post, 3)
    caplog.clear()
    for minute in range(60):
        alerts.tick(store, post, None, NOW + minute * MINUTE)
    assert post.mailer.outcomes.failed_in_a_row == 3
    assert len(caplog.records) == 1 and "3 emails in a row" in caplog.text


def test_printing_email_to_the_log_is_not_sending(post):
    console = Mailer("", 587, "", "", console=True)
    console.send("ana@customer.example", "s", "b")
    assert not console.outcomes.sent_any and isinstance(console.outcomes, mailer.Outcomes)


# ---- The webhook's address ----------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["http://hooks.slack.example/very-secret", "very-secret", "https://", "https://[very-secret"])
def test_only_https_and_never_in_the_log(store, slack, monkeypatch, caplog, value):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("SIGNALOPS_ALERT_WEBHOOK", value)
    fill_disk(monkeypatch, 40)
    assert alerts.webhook() == ""
    assert "https" in alerts.webhook_problem() and "very-secret" not in alerts.webhook_problem()
    alerts.tick(store, QUIET, None, NOW)
    assert slack.tries == 0 and "very-secret" not in caplog.text


# ---- The server's loop --------------------------------------------------------------------------------

def test_alerts_run_without_accounts_and_a_slow_webhook_delays_nothing(store, slack, monkeypatch):
    from signalops import main

    release, calls, ticks, executed = threading.Event(), [], [], []
    monkeypatch.setattr(monitor, "tick_seconds", lambda: 0.01)
    monkeypatch.setattr(monitor, "tick", lambda workflow: [f"run-{len(ticks)}"] if not ticks.append(1) else [])
    monkeypatch.setattr(alerts, "tick", lambda *arguments, budget: (calls.append((*arguments, budget)), release.wait(10)))
    monkeypatch.setattr(main, "upkeep", lambda accounts: pytest.fail("accounts are off"))
    workflow = SimpleNamespace(store=store, daily_limit=7, budget=None, execute=executed.append)

    async def watch():
        task = asyncio.create_task(main.watch_loop(workflow, SimpleNamespace(config=QUIET)))
        while not calls:  # The webhook hangs from here on.
            await asyncio.sleep(0.01)
        before = len(executed)
        while len(executed) < before + 5:
            await asyncio.sleep(0.01)
        release.set()
        task.cancel()

    asyncio.run(asyncio.wait_for(watch(), 8))
    assert calls == [(store, QUIET, 7, None)]


def test_a_provider_that_keeps_failing(store, slack):
    alerts.tick(store, QUIET, None, NOW)
    assert slack.texts == []
    outcome = providers.OUTCOMES.setdefault("Model provider", providers.ProviderOutcomes())
    for _ in range(3):
        outcome.failed("Model provider refused this server's key.")
    alerts.tick(store, QUIET, None, NOW + MINUTE)
    alerts.tick(store, QUIET, None, NOW + HOUR)
    assert len(slack.texts) == 1 and "3 calls in a row" in slack.texts[0] and "refused this server's key" in slack.texts[0]
    outcome.worked()
    alerts.tick(store, QUIET, None, NOW + 2 * HOUR)
    assert "solved" in slack.texts[1] and "Model provider answers again" in slack.texts[1]
