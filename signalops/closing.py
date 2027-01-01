"""Companies that leave, and contracts that end.

A company is deleted seven days after someone asked, so a mistake or a stolen session can be undone. `tick` runs in the
monitor's loop. Reminders are claimed in the database before they are sent, so a crash can lose one but never repeat it.
See docs/superpowers/specs/2026-12-31-close-company-contracts-design.md.
"""

import logging
import sqlite3
from datetime import date, datetime, timedelta

from .accounts import Accounts, moment
from .models import Contract
from .store import Actor, Store, WorkspaceBusy
from .updates import plain

LOG = logging.getLogger("signalops.closing")
WAIT = timedelta(days=7)
STEPS = (60, 30, 7, 0)  # Days before a contract's last day when the operator gets an email.


def day(value: date) -> str:
    return f"{value.day} {value:%B %Y}"


def schedule(store: Store, company_id: str, actor: Actor) -> str | None:
    """When the company will be deleted, or None when that was decided before."""
    due_at = (moment() + WAIT).isoformat()
    return due_at if store.schedule_closing(company_id, due_at, actor) else None


def save_contract(store: Store, company_id: str, contract: Contract, user_id: str) -> bool:
    summary = f"{contract.plan}, {day(contract.starts_on)} to {day(contract.ends_on)}"
    return store.write_contract(company_id, contract, _step(contract, moment().date()), summary, user_id)


def _step(contract: Contract, today: date) -> int | None:
    """The latest reminder whose day has come."""
    left = (contract.ends_on - today).days
    return min((step for step in STEPS if left <= step), default=None)


def tick(service: Accounts, time: datetime | None = None) -> None:
    """Delete what is due and send reminders. Trouble with one company never stops the others, and it is tried again."""
    if not service.config.companies:
        return
    time, store = time or moment(), service.store
    try:
        due, contracts = store.due_closings(time.isoformat()), store.running_contracts()
    except sqlite3.Error as exc:
        LOG.error("Closings could not be read (%s).", type(exc).__name__)
        return
    for company_id in due:
        try:
            _close(service, company_id, time)
        except WorkspaceBusy:
            LOG.info("A company closes when its last run has stopped.")
        except Exception as exc:
            LOG.error("A company could not be deleted (%s).", type(exc).__name__)
    try:
        store.reclaim()
    except sqlite3.Error as exc:
        LOG.warning("The database could not be rebuilt yet (%s).", type(exc).__name__)
    for company_id, name, contract, reminded in contracts:
        try:
            _remind(service, company_id, name, contract, reminded, time.date())
        except Exception as exc:
            LOG.error("A contract reminder failed (%s).", type(exc).__name__)


def _close(service: Accounts, company_id: str, time: datetime) -> None:
    name, owners = service.store.company_owners(company_id)
    service.store.stop_company_runs(company_id)
    if service.store.close_company(company_id, time.isoformat(), service.config.owner_email):
        shown = plain(name, "Your company")
        _send(service, owners, f"{shown} was deleted from SignalOps",
              f"{shown} and everything in it was deleted from SignalOps: its workspaces, campaigns, drafts and settings, and the accounts "
              "of people who were in no other workspace.\n\nEncrypted backups still hold a copy for up to 30 days. Then those are deleted too.\n")


def _remind(service: Accounts, company_id: str, name: str, contract: Contract, reminded: int | None, today: date) -> None:
    step = _step(contract, today)
    if step is None or (reminded is not None and step >= reminded):
        return
    service.store.note_reminder(company_id, step)
    left = (contract.ends_on - today).days
    when = f"in {left} days" if left > 1 else "tomorrow" if left == 1 else "today" if left == 0 else f"on {day(contract.ends_on)}, which has passed"
    shown = plain(name, "A company")
    _send(service, [], f"{shown}'s plan ends {when}",
          f"Company: {shown}\nPlan: {plain(contract.plan, '(see the console)')}\nLast day: {day(contract.ends_on)}\n\n"
          "Nothing stops by itself. Agree a renewal and save its dates, or close the company:\n\n"
          f"{service.config.base_url}/app#companies/{company_id}\n")


def _send(service: Accounts, owners: list[str], subject: str, body: str) -> None:
    """To a company's owners and the operator, each on their own, so nobody sees another's address."""
    if service.config.mailer:
        for email in dict.fromkeys([*owners, service.config.owner_email]):
            service.config.mailer.send(email, subject, body)


def tell_scheduled(service: Accounts, company_id: str, due_at: str, who: str) -> None:
    name, owners = service.store.company_owners(company_id)
    shown, on = plain(name, "Your company"), day(datetime.fromisoformat(due_at).date())
    undo = ("Write to us if this is a mistake" + (f": {service.config.support_email}" if service.config.support_email else "")
            if who == "SignalOps" else "To keep it, open Settings and choose Keep company")
    _send(service, owners, f"{shown} will be deleted from SignalOps on {on}",
          f"{plain(who, 'An owner')} asked to close {shown}. On {on} its workspaces, campaigns, drafts and settings are deleted, with the "
          "accounts of people who are in no other workspace. This cannot be undone after that day.\n\n"
          f"Until then everything works, and an owner can download it all in Settings:\n\n{service.config.base_url}/app#settings\n\n{undo}.\n")


def tell_kept(service: Accounts, company_id: str) -> None:
    name, owners = service.store.company_owners(company_id)
    shown = plain(name, "Your company")
    _send(service, owners, f"{shown} stays on SignalOps", f"The request to close {shown} was withdrawn. Nothing was deleted.\n")
