"""Check the settings before customers arrive: python -m signalops.check [--send-test]

It reads the same settings as the server, signs in to the mail server, and prints what is wrong and what to do about it.
It never prints a secret and changes nothing. The exit code is 1 when something would stop customers.
"""

import argparse
import os
import smtplib
import sys
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from . import alerts, costs, health, providers
from .accounts import AccountsConfig
from .integrations import Vault
from .mailer import Mailer
from .public import PublicConfig, _flag, allowed_hosts

ROOT = Path(__file__).resolve().parents[1]
Finding = tuple[str, str]  # "ok", "note" or "problem", and what to say.


def _set(name: str) -> bool:
    return bool(os.getenv(name, "").strip())


def settings() -> tuple[AccountsConfig | None, list[Finding]]:
    """What the settings alone show."""
    try:
        public, people = PublicConfig.from_env(), AccountsConfig.from_env()
        costs.check_settings()
    except (RuntimeError, ValueError) as exc:
        return None, [("problem", f"The server will not start: {exc}")]
    if not people.enabled:
        return people, [("note", "Accounts are off. Set SIGNALOPS_ACCOUNTS=1 to ask people to sign in.")]
    found: list[Finding] = [("ok", "Companies can register." if people.companies else "People sign in, and companies cannot register.")]
    host = urlsplit(people.base_url).hostname or ""
    hosts = allowed_hosts()
    if "*" not in hosts and host not in hosts:
        found.append(("problem", f"SIGNALOPS_ALLOWED_HOSTS does not include {host}, so the site would refuse its own address."))
    try:
        vault = Vault.from_env()
    except (RuntimeError, ValueError) as exc:
        found.append(("problem", str(exc)))
    else:
        found.append(("ok", "Customers' tokens can be stored encrypted.") if vault else
                     ("problem" if people.companies else "note", "SIGNALOPS_SECRET_KEY is not set, so nobody can connect HubSpot, a webhook or single sign-on."))
    if _set("FLY_APP_NAME") and not public.trust_proxy:
        found.append(("problem", "Set SIGNALOPS_TRUST_PROXY=1. Without it, all visitors look like one address and share one limit on sign-in emails."))
    if people.companies:
        found.append(("ok" if people.support_email else "note",
                      f"Customers are told to write to {people.support_email}." if people.support_email else
                      "SIGNALOPS_SUPPORT_EMAIL is not set, so customers see no address to write to."))
        found.append(("ok" if people.service_daily else "note", f"All companies together can start {people.service_daily} live runs a day."))
        found.append(("ok", f"Companies accept version {people.terms.version} of the terms when they register.") if people.terms else
                     ("note", "SIGNALOPS_TERMS_FILE is not set, so companies register without accepting any terms."))
        found.append(("note", "Hunter is on. Its terms need written consent for a service like this one.") if _flag("SIGNALOPS_HUNTER") else ("ok", "Hunter is off."))
    if _set("TAVILY_API_KEY") or _set("OPENAI_API_KEY"):
        found += money()
    for name, missing in (("TAVILY_API_KEY", "Search is off, so customers must paste page links."),
                          ("OPENAI_API_KEY", "No AI model is set. Drafts use the built-in templates.")):
        found.append(("ok", f"{name} is set. Check that the provider has a spending limit.") if _set(name) else ("note", missing))
    return people, found


def money() -> list[Finding]:
    """Whether the limit in dollars can do its work."""
    budget, model = costs.monthly_budget(), os.getenv("OPENAI_MODEL", "").strip() or "gpt-4o-mini"
    if budget is None:
        found: list[Finding] = [("problem", "SIGNALOPS_MONTHLY_BUDGET is not set, so nothing here limits what search and the model cost.")]
    elif budget < costs.RESERVE:
        found = [("problem", f"SIGNALOPS_MONTHLY_BUDGET is under {costs.shown(costs.RESERVE)}, which one live run may cost, so none can start.")]
    else:
        found = [("ok", f"Live research stops near {costs.shown(budget)} a month, by our own estimate.")]
    if _set("OPENAI_API_KEY") and costs.is_guess(model):
        found.append(("note", f"The price of {model} is not known, so a high one is assumed. Set SIGNALOPS_PRICE_INPUT and SIGNALOPS_PRICE_OUTPUT to dollars for a million tokens."))
    return found


def model() -> list[Finding]:
    """Whether the AI provider accepts the key. Asking is free."""
    if not (key := os.getenv("OPENAI_API_KEY", "").strip()):
        return []
    base, name = os.getenv("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1", os.getenv("OPENAI_MODEL", "").strip() or "gpt-4o-mini"
    problem = providers.model_problem(base, key, name)
    return [("problem", problem) if problem else ("ok", f"The provider accepts OPENAI_API_KEY and offers {name}.")]


def database(path: Path) -> list[Finding]:
    folder = path.resolve().parent
    if not folder.is_dir() or not os.access(folder, os.W_OK):
        return [("problem", f"The database folder {folder} is missing or read-only.")]
    free = health.free_mb(folder)
    return [("problem" if free < health.MIN_FREE_MB else "ok", f"The database disk has {free} MB free.")]


def mail(mailer: Mailer, owner: str, send_test: bool) -> list[Finding]:
    if mailer.console:
        return [("note", "Email is printed to the log instead of sent. That is only for your own computer.")]
    try:
        with mailer.connect():
            pass
    except (OSError, smtplib.SMTPException) as exc:
        return [("problem", f"The mail server {mailer.host} did not accept the connection or login ({type(exc).__name__}).")]
    found: list[Finding] = [("ok", f"The mail server {mailer.host} accepts the login.")]
    if send_test:
        sent = mailer.send(owner, "SignalOps test email", "Email from SignalOps works. Check that this did not land in spam.\n")
        found.append(("ok", "A test email is on its way to SIGNALOPS_OWNER_EMAIL.") if sent else
                     ("problem", "The mail server refused the test email. Check that the domain in SIGNALOPS_SMTP_FROM is verified."))
    elif owner:
        found.append(("note", "Run this again with --send-test to receive an email."))
    return found


def watching(people: AccountsConfig | None, send_test: bool) -> list[Finding]:
    """Whether the operator hears about trouble, and whether backups leave this server."""
    found: list[Finding] = []
    if problem := alerts.webhook_problem():
        found.append(("problem", problem))
    elif url := alerts.webhook():
        if not send_test:
            found.append(("ok", "Alerts go to SIGNALOPS_ALERT_WEBHOOK."))
        elif alerts.post(url, "SignalOps test alert: this webhook works."):
            found.append(("ok", "A test alert is on its way to SIGNALOPS_ALERT_WEBHOOK."))
        else:
            found.append(("problem", "SIGNALOPS_ALERT_WEBHOOK did not accept the test alert. Check the address."))
    elif people and people.mailer and people.owner_email:
        found.append(("note", "Alerts go to SIGNALOPS_OWNER_EMAIL only. Set SIGNALOPS_ALERT_WEBHOOK too, to hear about it when email fails."))
    else:
        found.append(("note", "Nobody is told about trouble. Set SIGNALOPS_ALERT_WEBHOOK to a Slack webhook to receive alerts."))
    missing = [name for name in alerts.BACKUP_SETTINGS if not _set(name)]
    if not missing:
        found.append(("ok", "Off-site backups are set up."))
    elif len(missing) == len(alerts.BACKUP_SETTINGS):
        found.append(("note", "Off-site backups are off."))
    else:
        found.append(("problem", f"Off-site backups are only half set up, so none is made. Still missing: {', '.join(missing)}."))
    return found


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m signalops.check", description="Check the settings before customers arrive.")
    parser.add_argument("--send-test", action="store_true", help="also email SIGNALOPS_OWNER_EMAIL and post to SIGNALOPS_ALERT_WEBHOOK")
    options = parser.parse_args(arguments)
    load_dotenv(ROOT / ".env")
    people, found = settings()
    found += database(Path(os.getenv("SIGNALOPS_DB", "").strip() or ROOT / "data" / "signalops.sqlite3"))
    if people and people.mailer:
        found += mail(people.mailer, people.owner_email, options.send_test and bool(people.owner_email))
    found += model()
    found += watching(people, options.send_test)
    for kind, text in found:
        print(f"{kind.upper():8}{text}")
    problems = sum(kind == "problem" for kind, _ in found)
    print(f"\n{problems} problem{'' if problems == 1 else 's'} to fix." if problems else "\nReady.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
