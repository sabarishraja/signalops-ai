"""Email updates: one after a person's first campaign run, and a weekly digest for people who turn it on.

`tick` runs in the monitor's loop. Each email is claimed in the database before it is sent, so a crash can lose one but
never repeat it, and the claim decides who may still see what. See
docs/superpowers/specs/2026-12-25-email-updates-retention-design.md.
"""

import logging
import secrets
import sqlite3
import unicodedata
from collections.abc import Callable
from datetime import datetime, timedelta
from urllib.parse import quote

from .accounts import Accounts, digest, moment
from .mailer import safe_name
from .models import Change, Digest, DigestSection, FirstRun
from .store import Store

LOG = logging.getLogger("signalops.updates")
SEND_HOUR = 8  # UTC, on Mondays.
SETTLE = timedelta(minutes=1)  # A change stamped this recently may not be saved yet. The next digest has it.
LINK_LIFETIME = timedelta(days=365)
MAX_COMPANIES = 10  # Listed for each workspace.
MAX_NAME = 80


def next_monday(time: datetime) -> datetime:
    day = (time + timedelta(days=-time.weekday() % 7)).replace(hour=SEND_HOUR, minute=0, second=0, microsecond=0)
    return day if day > time else day + timedelta(days=7)


def note_run(store: Store, user_id: str, workspace_id: str, run_id: str) -> None:
    """Remember a person's first run, for the email when it finishes. The run goes ahead even when this fails."""
    try:
        store.note_first_run(user_id, workspace_id, run_id)
    except sqlite3.Error as exc:
        LOG.warning("A first run was not noted (%s).", type(exc).__name__)


def tick(service: Accounts, time: datetime | None = None) -> None:
    """Send what is due. Trouble with one person's email never stops the others."""
    time = time or moment()
    store = service.store
    for user_id, workspace_id in _due(store.finished_first_runs):
        _safely(lambda: _first_run(service, user_id, workspace_id, time))
    for user_id in _due(lambda: store.due_digests(time.isoformat())):
        _safely(lambda: _weekly(service, user_id, time))


def _due(read: Callable[[], list]) -> list:
    try:
        return read()
    except sqlite3.Error as exc:
        LOG.error("Email updates could not be read (%s).", type(exc).__name__)
        return []


def _safely(action: Callable[[], None]) -> None:
    try:
        action()
    except Exception as exc:
        LOG.error("An email update failed (%s).", type(exc).__name__)


def _first_run(service: Accounts, user_id: str, workspace_id: str, time: datetime) -> None:
    found = service.store.take_first_run(user_id, workspace_id, time.isoformat())
    if found:
        assert service.config.mailer
        failed = found.status == "failed"
        service.config.mailer.send(found.email, "Your first research run could not finish" if failed else "Your first research run is finished",
                                   first_run_text(found, service.config.base_url))


def _weekly(service: Accounts, user_id: str, time: datetime) -> None:
    token = secrets.token_urlsafe(32)
    found = service.store.take_digest(
        user_id, time.isoformat(), (time - SETTLE).isoformat(), next_monday(time).isoformat(), digest(token), (time - LINK_LIFETIME).isoformat())
    if found is None:
        return
    link = f"{service.config.base_url}/unsubscribe?token={token}"
    total = sum(len(section.changes) for section in found.sections)
    assert service.config.mailer
    if not service.config.mailer.send(found.email, f"{_count(total, 'change')} at companies you follow", digest_text(found, service.config.base_url, link), link):
        service.store.reopen_digest(user_id, found.since, found.until)


# ---- The words. Nothing here comes from a web page except company names, which go through `plain`. --------

def plain(name: str, instead: str) -> str:
    """A name for an email, or `instead` when a mail app or a hurried reader could take it for a link."""
    shown = "".join(char for char in unicodedata.normalize("NFKC", name) if char.isspace() or unicodedata.category(char)[0] != "C")
    return safe_name(shown.replace("\u3002", "."), instead)[:MAX_NAME] or instead


def _count(number: int, noun: str, many: str = "") -> str:
    return f"{number} {noun if number == 1 else many or noun + 's'}"


def _page(base_url: str, workspace_id: str, page: str) -> str:
    return f"{base_url}/app?workspace={quote(workspace_id, safe='')}#{page}"


def first_run_text(found: FirstRun, base_url: str) -> str:
    name = plain(found.campaign, "your campaign")
    if found.status == "failed":
        body = (f"The agents could not finish {name}.\n\nSee what stopped them, and try again:\n\n"
                f"{_page(base_url, found.workspace_id, 'activity')}\n")
    else:
        body = (f"The agents finished {name}.\n\n"
                f"Accounts researched: {found.researched}\nDrafts ready for review: {found.ready}\nAccounts held: {found.held}\n\n"
                + ("A held account has no reason to write yet. Add a page about it and run the research again.\n\n" if found.held else "")
                + f"Open the review queue:\n\n{_page(base_url, found.workspace_id, 'review')}\n\nNothing is sent to anyone until your team approves it.\n")
    return body + ("\nThis is the only email about your runs in this workspace. For a weekly summary of what changes, turn it on in Your account:\n\n"
                   f"{base_url}/app#me\n")


def _company_line(name: str, changes: list[Change]) -> str:
    kinds = {"new_signal": "new signal", "new_source": "new source"}
    found = dict.fromkeys(f"{kinds[item.kind]}: {plain(item.category, 'other')}" for item in changes)
    return f"- {name}{' (sample data)' if changes[0].simulated else ''}: {', '.join(found)}\n"


def _section_text(section: DigestSection, base_url: str) -> str:
    companies: dict[tuple[str, bool], list[Change]] = {}
    for item in section.changes:
        companies.setdefault((plain(item.account, "A company"), item.simulated), []).append(item)
    lines = [_company_line(name, changes) for (name, _), changes in companies.items()]
    more = len(lines) - MAX_COMPANIES
    used = str(section.live_used) + ("" if section.live_limit is None else f" of {section.live_limit}")
    return (plain(section.name, "A workspace") + "\n\n" + "".join(lines[:MAX_COMPANIES])
            + (f"- and {_count(more, 'more company', 'more companies')}\n" if more > 0 else "")
            + f"\nDrafts waiting for review: {section.waiting}\nLive runs used this month: {used}\n"
            + ("" if section.company_used is None else f"Your whole company: {section.company_used} of {section.company_limit}\n")
            + f"\nSee the changes:\n{_page(base_url, section.workspace_id, 'monitoring')}\n\n")


def digest_text(found: Digest, base_url: str, link: str) -> str:
    since = datetime.fromisoformat(found.since)
    quiet = f"No changes in your other {'workspace' if found.quiet == 1 else f'{found.quiet} workspaces'}.\n\n" if found.quiet else ""
    return (f"What SignalOps found since {since:%B} {since.day}.\n\n" + "".join(_section_text(item, base_url) for item in found.sections) + quiet
            + f"You turned on this weekly email. To stop it, open this link:\n\n{link}\n")
