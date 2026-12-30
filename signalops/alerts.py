"""Tell the operator when the service itself needs attention: backups, today's live runs, email and disk.

`tick` runs in the server's loop. Each condition sends one message when it starts, one a day while it lasts and one when
it clears. The messages hold only numbers and times, never a customer's text. Without SIGNALOPS_ALERT_WEBHOOK and
without email, nothing is sent.
"""

import json
import logging
import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from urllib.parse import urlsplit

from . import costs, health, providers
from .accounts import AccountsConfig, moment
from .providers import ProviderError, post_public
from .store import SERVICE, Store

LOG = logging.getLogger("signalops.alerts")
STATE = "alerts.state"
BACKUP_SETTINGS = ("BUCKET_NAME", "AWS_ENDPOINT_URL_S3", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "SIGNALOPS_BACKUP_KEY")
BACKUP_LATE = timedelta(hours=26)
AWAKE = timedelta(minutes=30)  # A server that slept makes its copy when it wakes. Judge it only after that.
REMIND = timedelta(days=1)
RETRY = timedelta(minutes=10)  # After a message that nobody accepted.
FAILED_EMAILS = 3
FAILED_CALLS = 3
TIMEOUT = 5.0
# What was last remembered, by database. It keeps a full disk, which cannot be written to, from repeating its alert every minute.
MEMORY: dict[str, dict[str, Any]] = {}
# True: wrong. False: fine. None: not known yet. OFF: not in use, so there is nothing to say, not even that it is solved.
OFF = "off"
Reading = tuple[bool | str | None, str]  # With the words for it.


def webhook_problem() -> str:
    """Why SIGNALOPS_ALERT_WEBHOOK cannot be used, without repeating it: whoever knows the address can post to it."""
    url = os.getenv("SIGNALOPS_ALERT_WEBHOOK", "").strip()
    try:
        good = not url or (urlsplit(url).scheme == "https" and bool(urlsplit(url).hostname))
    except ValueError:
        good = False
    return "" if good else "SIGNALOPS_ALERT_WEBHOOK must be a full https address. No alert goes there."


def webhook() -> str:
    return "" if webhook_problem() else os.getenv("SIGNALOPS_ALERT_WEBHOOK", "").strip()


def post(url: str, text: str) -> bool:
    try:
        status = post_public(url, json.dumps({"text": text}).encode(), {"Content-Type": "application/json", "User-Agent": "SignalOps-Alerts/1"}, TIMEOUT)
    except (OSError, ValueError, ProviderError) as exc:
        LOG.warning("The alert webhook did not answer (%s).", type(exc).__name__)
        return False
    if not 200 <= status < 300:
        LOG.warning("The alert webhook answered %s.", status)
    return 200 <= status < 300


def destinations(people: AccountsConfig) -> dict[str, Callable[[str, str], bool]]:
    """Where a message can go: each takes a subject and a text."""
    found: dict[str, Callable[[str, str], bool]] = {}
    if url := webhook():
        found["webhook"] = lambda subject, text: post(url, text)
    if people.mailer and people.owner_email:
        found["email"] = partial(people.mailer.send, people.owner_email)
    return found


# ---- What can be wrong ------------------------------------------------------------------------------

def _shown(time: datetime) -> str:
    return f"{time.day} {time:%B %H:%M} UTC"


def _time(value: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return found.astimezone(UTC) if found.tzinfo else found.replace(tzinfo=UTC)


def _backup(store: Store, state: dict[str, Any], time: datetime) -> Reading:
    since = _time(state.get("backups_since"))
    if since is None:
        return OFF, ""
    last = _time(store.state("offsite.last_success"))
    if time - max(since, last or since) <= BACKUP_LATE:
        return False, f"An off-site backup succeeded at {_shown(last)}." if last else "Off-site backups were set up again."
    if time - (_time(state.get("woke")) or time) < AWAKE:
        return None, ""
    ago = _shown(last) if last else f"backups were set up on {_shown(since)}"
    return True, f"no off-site backup has succeeded since {ago}. One is due every day. Look for \"offsite\" in the server's log."


def _runs(store: Store, limit: int | None, is_open: bool, time: datetime) -> Reading:
    if not limit:  # No limit, or the operator paused live runs.
        return OFF, ""
    with store.connect() as connection:
        used = store.usage(connection, time.date().isoformat(), SERVICE)
    # Once told, a returned run or two is not news: it clears below 70%, which a new day does by itself.
    if used * 100 < limit * (70 if is_open else 80):
        return False, f"{used} of today's {limit} live runs are used."
    return True, (f"{used} of today's {limit} live runs are used. At the limit, new research waits until 00:00 UTC. "
                  "SIGNALOPS_SERVICE_DAILY_RUNS sets the limit.")


def _budget(store: Store, budget: int | None, is_open: bool, time: datetime) -> Reading:
    if not budget:
        return OFF, ""
    with store.connect() as connection:
        spent = store.spent(connection, f"{time:%Y-%m}")
    words = f"live research has cost about {costs.shown(spent)} of {costs.shown(budget)} this month"
    if spent * 100 < budget * 80:
        return False, f"{words[0].upper()}{words[1:]}."
    return True, f"{words}. At the limit it pauses until next month. SIGNALOPS_MONTHLY_BUDGET sets the limit."


def _email(people: AccountsConfig) -> Reading:
    if people.mailer is None:
        return OFF, ""
    outcomes = people.mailer.outcomes
    if outcomes.failed_in_a_row >= FAILED_EMAILS:
        return True, (f"{outcomes.failed_in_a_row} emails in a row could not be sent, so people may not get sign-in links. "
                      "Check the email provider, then run python -m signalops.check --send-test.")
    # The count starts again with the server, so after a restart only an email that was sent proves that it works.
    return (False, "Email is being sent again.") if outcomes.sent_any else (None, "")


def _provider(service: str) -> Reading:
    outcomes = providers.OUTCOMES.get(service)
    if outcomes is None:
        return None, ""
    if outcomes.failed_in_a_row >= FAILED_CALLS:
        return True, f"{outcomes.failed_in_a_row} calls in a row failed, so live research is worse or stopped. {outcomes.problem}"
    return (False, f"{service} answers again.") if outcomes.worked_once and not outcomes.failed_in_a_row else (None, "")


def _disk(store: Store, is_open: bool) -> Reading:
    free = health.free_mb(store.path.parent)
    if free >= health.MIN_FREE_MB * (1.2 if is_open else 1):  # Room above the limit, or a disk that hovers there would send all day.
        return False, f"The database disk has {free} MB free."
    return True, f"the database disk has {free} MB free. Below {health.MIN_FREE_MB} MB, new work can fail. Make the volume larger or delete old data."


# ---- What was said ----------------------------------------------------------------------------------

def _recall(store: Store, time: datetime) -> dict[str, Any]:
    key = str(store.path)
    if key not in MEMORY:
        state: Any = None
        try:
            state = json.loads(store.state(STATE) or "{}")
        except (sqlite3.Error, ValueError) as exc:
            LOG.warning("What the alerts last said could not be read (%s).", type(exc).__name__)
        good = isinstance(state, dict) and isinstance(state.get("open", {}), dict)
        MEMORY[key] = {"woke": time.isoformat(), "backups_since": state.get("backups_since") if good else None, "open": state.get("open", {}) if good else {}}
    return MEMORY[key]


def _remember(store: Store, state: dict[str, Any]) -> None:
    try:
        store.set_state(STATE, json.dumps(state))
    except sqlite3.Error as exc:
        LOG.warning("What the alerts said could not be saved (%s).", type(exc).__name__)


def _deliver(name: str, solved: bool, text: str, channels: dict[str, Callable[[str, str], bool]]) -> bool:
    """True when somebody was told, or when nobody can be. Email is not asked to report that email fails."""
    usable = {key: send for key, send in channels.items() if solved or name != "email" or key != "email"}
    if not usable:
        LOG.error("An alert has nowhere to go. %s", text)
        return True
    subject = "SignalOps: problem solved" if solved else "SignalOps needs attention"
    return any([send(subject, text) for send in usable.values()])  # A list: every one of them is tried.


def _report(store: Store, state: dict[str, Any], name: str, reading: Reading, channels: dict[str, Callable[[str, str], bool]], time: datetime) -> None:
    wrong, words = reading
    entry = state["open"].get(name)
    if wrong is None or (entry is None and wrong is not True):
        return
    if wrong == OFF:
        del state["open"][name]
        _remember(store, state)
        return
    if entry is None or bool(entry.get("solved")) == wrong:  # It starts, clears, or comes back before "solved" could be said.
        entry = state["open"][name] = {"since": time.isoformat(), "told": False, **(entry or {}), "solved": not wrong, "next": time.isoformat()}
    if time < (_time(entry.get("next")) or time):
        return
    entry["next"] = (time + RETRY).isoformat()
    _remember(store, state)  # Before sending, so a crash or a full disk cannot make it repeat every minute.
    server = os.getenv("FLY_APP_NAME", "").strip()  # Tells staging from live.
    start = f"SignalOps ({server}): " if server else "SignalOps: "
    if not wrong:
        text = f"{start}solved. {words}"
    elif entry.get("told"):
        text = f"{start}still a problem since {_shown(_time(entry.get('since')) or time)}: {words}"
    else:
        text = start + words
    if not _deliver(name, not wrong, text, channels):
        return
    if wrong:
        entry.update(told=True, next=(time + REMIND).isoformat())
    else:
        del state["open"][name]
    _remember(store, state)


def tick(store: Store, people: AccountsConfig, daily_limit: int | None, time: datetime | None = None, budget: int | None = None) -> None:
    """Look at each condition and say what is due. Never raises: trouble with one never stops the others or the server."""
    try:
        time = time or moment()
        state = _recall(store, time)
        backups = all(os.getenv(name, "").strip() for name in BACKUP_SETTINGS)
        if backups != bool(_time(state["backups_since"])):  # The first copy is due 26 hours after backups are first seen here.
            state["backups_since"] = time.isoformat() if backups else None
            _remember(store, state)
        channels = destinations(people)
    except Exception as exc:
        LOG.error("Alerts could not run (%s).", type(exc).__name__)
        return
    if not channels:
        return
    checks: dict[str, Callable[[], Reading]] = {
        "disk": lambda: _disk(store, "disk" in state["open"]), "backup": lambda: _backup(store, state, time),
        "runs": lambda: _runs(store, daily_limit, "runs" in state["open"], time), "email": lambda: _email(people),
        "budget": lambda: _budget(store, budget, "budget" in state["open"], time),
        "model": lambda: _provider("Model provider"), "search": lambda: _provider("Search provider"),
    }
    for name, check in checks.items():
        try:
            _report(store, state, name, check(), channels, time)
        except Exception as exc:
            LOG.error("The %s alert failed (%s).", name, type(exc).__name__)
