"""Single sign-on rules: who may set it up, which addresses it speaks for, and who comes in.

Anyone can register a company and name a provider of their own, so a provider is believed only about addresses in email
domains approved for that company: by the operator, or by a DNS record the company added. The designs are in
docs/superpowers/specs: 2026-12-25-sso-design.md and 2027-01-02-domain-proof-design.md.
"""

import base64
import hashlib
import logging
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from . import dns_lookup, oidc
from .accounts import MAX_PEOPLE, SHORT_SESSION, Accounts, Refused, digest, moment
from .integrations import Unreadable, Vault, VaultMissing
from .models import SsoChange, SsoConfig, SsoInput, SsoState, User, normal_email
from .oidc import Problem
from .providers import normalize_domain
from .public import LimitExceeded
from .store import Actor

LOG = logging.getLogger("signalops.sso")
STATE_LIFETIME = timedelta(minutes=10)
SESSION_LIFETIME = SHORT_SESSION
PER_PLACE_HOURLY = 240  # An office shares one address, and a sign-in takes two requests.
CHECKS_HOURLY = 30  # Times a company may save its provider, which makes a request each time.
DOMAIN_CHECKS_HOURLY = 30  # DNS lookups a company may ask for.
MAX_CODES = 5  # Domains a company may be proving at once.
CODE_LIFETIME = timedelta(days=14)
DNS_AT_ONCE = 4  # A slow lookup holds one of the server's threads for five seconds.
DNS_TURNS = threading.BoundedSemaphore(DNS_AT_ONCE)
REFUSALS_HOURLY = 20  # Refused sign-ins written to a company's audit log.
CALLBACK = "/api/auth/sso/callback"
SYSTEM: Actor = ("operator", "", "")  # Shown as "SignalOps".

# Anyone can have an address here, so no company owns one of these domains.
MAILBOX_NAMES = frozenset({"gmail", "googlemail", "outlook", "hotmail", "yahoo", "gmx", "yandex"})  # With any ending.
MAILBOX_DOMAINS = frozenset("""live.com live.co.uk live.fr live.nl live.ca live.com.au msn.com passport.com ymail.com rocketmail.com myyahoo.com aol.com
aim.com icloud.com me.com mac.com proton.me protonmail.com protonmail.ch pm.me web.de t-online.de freenet.de posteo.de mailbox.org mail.com email.com
usa.com zoho.com zohomail.com zohomail.eu ya.ru mail.ru inbox.ru list.ru bk.ru rambler.ru qq.com foxmail.com 163.com 126.com yeah.net sina.com sina.cn
sohu.com naver.com daum.net hanmail.net fastmail.com fastmail.fm hey.com tutanota.com tutanota.de tuta.com tuta.io tutamail.com hushmail.com duck.com
mozmail.com rediffmail.com orange.fr wanadoo.fr free.fr laposte.net sfr.fr libero.it virgilio.it tiscali.it alice.it btinternet.com sky.com
virginmedia.com ntlworld.com talktalk.net comcast.net verizon.net att.net sbcglobal.net bellsouth.net cox.net charter.net spectrum.net earthlink.net
shaw.ca rogers.com sympatico.ca telus.net bigpond.com optusnet.com.au uol.com.br bol.com.br terra.com.br seznam.cz wp.pl o2.pl onet.pl interia.pl
telenet.be skynet.be ziggo.nl kpnmail.nl bluewin.ch mailinator.com guerrillamail.com yopmail.com 10minutemail.com onmicrosoft.com""".split())


class NotFound(Exception):
    """There is no open code for this domain."""


def record_for(domain: str, code: str) -> dict[str, str]:
    """The DNS record that proves a domain, as Settings shows it."""
    return {"domain": domain, "name": "_signalops." + domain, "value": "signalops-verify=" + code}


def is_mailbox_domain(domain: str) -> bool:
    return domain in MAILBOX_DOMAINS or domain.split(".")[0] in MAILBOX_NAMES


def clean_domain(value: str) -> str:
    """An email domain a company can own, or a ValueError in words for whoever typed it."""
    domain = normalize_domain(value)
    try:
        normal_email("someone@" + domain)
    except ValueError as exc:
        raise ValueError("Enter an email domain, for example company.com.") from exc
    if is_mailbox_domain(domain):
        raise ValueError(f"{domain} gives mailboxes to anyone, so no company can own its addresses.")
    return domain


def derive(cookie: str, purpose: str) -> str:
    """The nonce and the PKCE verifier come from the browser's cookie, so the database holds nothing that finishes a sign-in."""
    return hashlib.sha256(f"{purpose}\n{cookie}".encode()).hexdigest()


class Sso:
    def __init__(self, accounts: Accounts, vault: Vault | None) -> None:
        self.accounts = accounts
        self.store = accounts.store
        self.config = accounts.config
        self.vault = vault
        self.redirect_uri = self.config.base_url + CALLBACK

    def _count(self, connection: sqlite3.Connection, key: str, limit: int) -> bool:
        """Count one use this hour. False when the limit is reached."""
        hour = moment().strftime("%Y-%m-%dT%H")
        if self.store.usage(connection, hour, key) >= limit:
            return False
        self.store.add_usage(connection, hour, key)
        return True

    # ---- Settings --------------------------------------------------------------------------

    def is_home(self, workspace_id: str) -> str | None:
        """The company this workspace speaks for, or None. Only a company's main workspace does: its owners own
        the company."""
        with self.store.connect() as connection:
            company_id = self.store.company_of(connection, workspace_id)
            return company_id if company_id and self.store.main_workspace(connection, company_id) == workspace_id else None

    def status(self, company_id: str) -> dict[str, Any]:
        """What Settings shows. Never the secret."""
        with self.store.connect() as connection:
            saved, domains = self.store.sso(connection, company_id), self.store.domains(connection, company_id)
            codes = self.store.domain_codes(connection, company_id, moment().isoformat())
        shown = saved.model_dump(include={"issuer", "client_id", "role", "required", "proven"}) if saved else {}
        return {"home": True, "can_store": self.vault is not None, "redirect_uri": self.redirect_uri, "domains": domains,
                "pending": [record_for(domain, code) for domain, code in codes.items()], "configured": saved is not None} | shown

    def save(self, company_id: str, payload: SsoInput, actor: Actor) -> None:
        """Check the provider's published configuration, then save it. A sign-in has to work again before it can be required."""
        if self.vault is None:
            raise VaultMissing()
        with self.store.connect(write=True) as connection:
            saved = self.store.sso(connection, company_id)
            if not self._count(connection, "signin-sso-check:" + company_id, CHECKS_HOURLY):
                raise LimitExceeded("Single sign-on was changed too many times. Try again in an hour.")
        if not payload.client_secret and saved is None:
            raise ValueError("Enter the client secret.")
        issuer = oidc.discover(payload.issuer).issuer
        with self.store.connect(write=True) as connection:
            saved = self.store.sso(connection, company_id)
            sealed = self.vault.seal({"client_secret": payload.client_secret}) if payload.client_secret else ""
            if not sealed:
                # Otherwise an owner could have the saved secret sent to a server of their own.
                if saved is None or (saved.issuer, saved.client_id) != (issuer, payload.client_id):
                    raise ValueError("Enter the client secret again when you change the issuer or client ID.")
                sealed = saved.sealed
            self.store.save_sso(connection, SsoConfig(
                company_id=company_id, issuer=issuer, client_id=payload.client_id, sealed=sealed, version=str(uuid4()),
                role=saved.role if saved else "viewer", required=False, proven=False))
            self.store.write_company_event(connection, company_id, actor, "sso.changed",
                                           issuer + (". It is no longer required" if saved and saved.required else ""))

    def change(self, company_id: str, payload: SsoChange, actor: Actor) -> None:
        with self.store.connect(write=True) as connection:
            saved = self.store.sso(connection, company_id)
            if saved is None:
                raise Refused("Set up single sign-on first.")
            if payload.required is not None and payload.required != saved.required:
                domains = self.store.domains(connection, company_id)
                if payload.required and not (saved.proven and domains):
                    raise Refused("Sign in with single sign-on once before you require it, so nobody is locked out.")
                saved.required = payload.required
                if payload.required:
                    for domain in domains:
                        self._shorten(connection, domain)
                self.store.write_company_event(connection, company_id, actor, "sso.required" if saved.required else "sso.optional", ", ".join(domains))
            if payload.role is not None and payload.role != saved.role:
                saved.role = payload.role
                self.store.write_company_event(connection, company_id, actor, "sso.role_changed", f"New people join as {saved.role}")
            self.store.save_sso(connection, saved)

    def _shorten(self, connection: sqlite3.Connection, domain: str) -> None:
        """Sessions from emailed links must not outlast the requirement by a month."""
        self.store.shorten_sessions(connection, domain, (moment() + SESSION_LIFETIME).isoformat(), self.config.owner_email)

    def remove(self, company_id: str, actor: Actor) -> None:
        with self.store.connect(write=True) as connection:
            if self.store.delete_sso(connection, company_id):
                self.store.write_company_event(connection, company_id, actor, "sso.removed", "Emailed links work again")

    # ---- Proving a domain by DNS -----------------------------------------------------------

    def ask_domain(self, company_id: str, value: str) -> None:
        """Make the code that proves a domain. Asking again keeps it, since the record may already be in DNS."""
        domain, time = clean_domain(value), moment()
        with self.store.connect(write=True) as connection:
            if domain in self.store.domains(connection, company_id):
                raise Refused(f"{domain} is already approved for your company.")
            codes = self.store.domain_codes(connection, company_id, time.isoformat())
            if domain in codes:
                return
            if len(codes) >= MAX_CODES:
                raise Refused(f"You can prove {MAX_CODES} domains at a time. Finish or cancel one first.")
            self.store.add_domain_code(connection, company_id, domain, secrets.token_urlsafe(32), (time + CODE_LIFETIME).isoformat())

    def check_domain(self, company_id: str, domain: str, actor: Actor) -> None:
        """Look for the record, and approve the domain when it is there."""
        with self.store.connect(write=True) as connection:
            code = self.store.domain_codes(connection, company_id, moment().isoformat()).get(domain)
            if code is None:
                raise NotFound()
            if not self._count(connection, "signin-domain-check:" + company_id, DOMAIN_CHECKS_HOURLY):
                raise LimitExceeded("DNS was checked too many times. Try again in an hour.")
        record = record_for(domain, code)
        if not DNS_TURNS.acquire(blocking=False):
            raise LimitExceeded("Other domains are being checked right now. Try again in a minute.")
        try:
            found = [value.strip() for value in dns_lookup.txt(record["name"])]
        except dns_lookup.Alias as exc:
            raise Refused(f"{record['name']} points to another name (CNAME). Add the TXT record at that name itself.") from exc
        finally:
            DNS_TURNS.release()
        if record["value"] not in found:
            raise Refused(f"A record was found at {record['name']}, but with a different value. Copy the value again." if found else
                          f"No record was found at {record['name']} yet. A new record can take an hour or more to appear.")
        with self.store.connect(write=True) as connection:
            # The lookup took a while. The code may have been cancelled, or used in another tab.
            if self.store.domain_codes(connection, company_id, moment().isoformat()).get(domain) != code:
                raise NotFound()
            holder = self.store.domain_holder(connection, domain)
            if holder and holder[0] == company_id:
                raise Refused(f"{domain} is already approved for your company.")
            if holder:
                raise Refused(f"{domain} is already used by another company here. Contact SignalOps.")
            self._approve(connection, company_id, domain, actor, "company.domain_proven", f"{domain}, by DNS record")

    def cancel_domain(self, company_id: str, domain: str) -> bool:
        with self.store.connect(write=True) as connection:
            return self.store.delete_domain_code(connection, company_id, domain)

    def _approve(self, connection: sqlite3.Connection, company_id: str, domain: str, actor: Actor, action: str, summary: str) -> None:
        self.store.add_domain(connection, company_id, domain)
        # A code works once: a record left in DNS must prove nothing after the domain was removed, or sold.
        self.store.delete_domain_code(connection, company_id, domain)
        saved = self.store.sso(connection, company_id)
        if saved and saved.required:
            self._shorten(connection, domain)
        self.store.write_company_event(connection, company_id, actor, action, summary)

    # ---- The operator ----------------------------------------------------------------------

    def approve_domain(self, company_id: str, value: str, actor: Actor) -> None:
        domain = clean_domain(value)
        with self.store.connect(write=True) as connection:
            holder = self.store.domain_holder(connection, domain)
            if holder:
                raise Refused(f"{domain} is already approved for {'this company' if holder[0] == company_id else holder[1]}.")
            self._approve(connection, company_id, domain, actor, "company.domain_approved", domain)

    def remove_domain(self, company_id: str, domain: str, actor: Actor) -> bool:
        """Its provider no longer speaks for the domain, and whoever it signed in there is signed out."""
        with self.store.connect(write=True) as connection:
            if not self.store.delete_domain(connection, company_id, domain):
                return False
            self.store.delete_domain_code(connection, company_id, domain)  # An older release may have left one.
            self.store.shorten_sessions(connection, domain, moment().isoformat(), self.config.owner_email)
            self.store.write_company_event(connection, company_id, actor, "company.domain_removed", domain)
        return True

    def allow_links(self, company_id: str, actor: Actor) -> None:
        """The way back in when a company's provider or its secret stopped working."""
        with self.store.connect(write=True) as connection:
            saved = self.store.sso(connection, company_id)
            if saved and saved.required:
                self.store.save_sso(connection, saved.model_copy(update={"required": False}))
                self.store.write_company_event(connection, company_id, actor, "company.sso_optional", "Emailed links work again")

    # ---- Signing in ------------------------------------------------------------------------

    def limit(self, place: str) -> None:
        with self.store.connect(write=True) as connection:
            if not self._count(connection, "signin-sso-place:" + place[:32], PER_PLACE_HOURLY):
                raise LimitExceeded("Too many sign-ins were tried. Try again in an hour.")

    def _usable(self, connection: sqlite3.Connection, domain: str) -> SsoConfig | None:
        found = self.store.sso_for(connection, domain)
        return found[0] if found and found[1] else None

    def offered(self, email: str) -> bool:
        with self.store.connect() as connection:
            return self._usable(connection, email.rpartition("@")[2]) is not None

    def start(self, email: str) -> tuple[str, str]:
        """The provider's address to go to, and the value of the cookie that ties the answer to this browser."""
        with self.store.connect() as connection:
            saved = self._usable(connection, email.rpartition("@")[2])
        if saved is None:
            raise Problem("domain", "This address does not use single sign-on.")
        provider = oidc.discover(saved.issuer)
        if provider.issuer != saved.issuer:
            raise Problem("provider", "The provider now names a different issuer.")
        state, cookie, time = secrets.token_urlsafe(32), secrets.token_urlsafe(32), moment()
        challenge = hashlib.sha256(derive(cookie, "verifier").encode()).digest()
        with self.store.connect(write=True) as connection:
            self.store.purge_expired(connection, time.isoformat())
            self.store.add_sso_state(connection, digest(state), SsoState(
                browser=digest(cookie), company_id=saved.company_id, version=saved.version, token_endpoint=provider.token_endpoint,
                jwks_uri=provider.jwks_uri, secret_in_body=provider.secret_in_body), (time + STATE_LIFETIME).isoformat())
        query = urlencode({
            "response_type": "code", "client_id": saved.client_id, "redirect_uri": self.redirect_uri, "scope": "openid email profile",
            "state": state, "nonce": derive(cookie, "nonce"), "code_challenge": base64.urlsafe_b64encode(challenge).decode().rstrip("="),
            "code_challenge_method": "S256", "login_hint": email,
        })
        address = provider.authorization_endpoint
        return address.partition("#")[0] + ("&" if "?" in address else "?") + query, cookie

    def finish(self, state: str, code: str, error: str, issuer: str, cookie: str, agent: str) -> str:
        """Check what the provider sent back and sign the person in. Returns the new session's secret, or raises Problem."""
        with self.store.connect(write=True) as connection:
            started = self.store.take_sso_state(connection, digest(state), moment().isoformat())
        if started is None or not cookie or not secrets.compare_digest(started.browser, digest(cookie)):
            raise Problem("expired", "The sign-in was already used, expired or began in another browser.")
        try:
            return self._finish(started, code, error, issuer, cookie, agent)
        except Problem as problem:
            LOG.info("Single sign-on was refused (%s).", problem.code)
            with self.store.connect(write=True) as connection:
                if self._count(connection, "signin-sso-refused:" + started.company_id, REFUSALS_HOURLY):
                    self.store.write_company_event(connection, started.company_id, SYSTEM, "sso.refused", problem.detail)
            raise

    def _finish(self, started: SsoState, code: str, error: str, issuer: str, cookie: str, agent: str) -> str:
        with self.store.connect() as connection:
            saved, domains = self.store.sso(connection, started.company_id), set(self.store.domains(connection, started.company_id))
        if saved is None or saved.version != started.version:
            raise Problem("expired", "The single sign-on settings changed during the sign-in.")
        if error or not code:
            raise Problem("provider", "The provider did not sign the person in.")
        if issuer and issuer != saved.issuer:
            raise Problem("provider", "The answer came from another provider.")
        if self.vault is None:
            raise Problem("provider", "SignalOps cannot read the saved client secret.")
        try:
            secret = self.vault.open(saved.sealed)["client_secret"]
        except Unreadable as exc:
            raise Problem("provider", "SignalOps can no longer read the saved client secret. Enter it again.") from exc
        provider = oidc.Provider(saved.issuer, "", started.token_endpoint, started.jwks_uri, started.secret_in_body)
        token = oidc.exchange(provider, saved.client_id, secret, code, derive(cookie, "verifier"), self.redirect_uri)
        status, keys = oidc.fetch_json(provider.jwks_uri)
        if status != 200:
            raise Problem("provider", "The provider's signing keys could not be read.")
        claims = oidc.check_id_token(token, keys, saved.issuer, saved.client_id, derive(cookie, "nonce"), moment().timestamp())
        email = self._address(claims, saved, domains)
        name = " ".join(str(claims.get("name") or "").split())
        return self._sign_in(started, email, name[:80] if name.isprintable() else "", agent)

    def _address(self, claims: dict[str, Any], saved: SsoConfig, domains: set[str]) -> str:
        """The address the provider vouches for, if it may speak for it at all."""
        given = claims.get("email")
        try:
            email = normal_email(given) if isinstance(given, str) and given.isprintable() else ""
        except ValueError:
            email = ""
        if not email:
            raise Problem("email", "The provider sent no email address. Add the email claim to the ID token.")
        domain = email.rpartition("@")[2]
        if domain not in domains:
            raise Problem("domain", f"{domain} is not one of your approved email domains.")
        if email == self.config.owner_email:
            raise Problem("domain", "This address cannot use your single sign-on.")
        oidc.check_email_is_verified(claims, saved.issuer, domains)
        return email

    def _sign_in(self, started: SsoState, email: str, name: str, agent: str) -> str:
        """One transaction. What was checked before the provider's requests is checked again, since they take seconds."""
        time = moment()
        with self.store.connect(write=True) as connection:
            saved = self._usable(connection, email.rpartition("@")[2])
            if saved is None or (saved.company_id, saved.version) != (started.company_id, started.version):
                raise Problem("domain", "Single sign-on was turned off, or its settings changed, during the sign-in.")
            user = self.store.ensure_user(connection, email, time.isoformat())
            if name and not user.name:
                self.store.name_user(connection, user.id, name)
            self._add_to_company(connection, user, saved, time)
            actor: Actor = ("user", user.id, "")
            for workspace_id in self.store.company_workspaces(connection, saved.company_id, user.id):
                self.store.write_event(connection, workspace_id, actor, "sso.signed_in", user.id, email)
            if not saved.proven:
                self.store.save_sso(connection, saved.model_copy(update={"proven": True}))
            session = secrets.token_urlsafe(32)
            self.store.add_session(connection, digest(session), user.id, time.isoformat(), (time + SESSION_LIFETIME).isoformat(), agent[:200])
        return session

    def _add_to_company(self, connection: sqlite3.Connection, user: User, saved: SsoConfig, time: datetime) -> None:
        """Accept this company's invitations, or add someone new to its first workspace. Raising undoes the whole sign-in."""
        home = self.store.main_workspace(connection, saved.company_id)
        assert home
        for invitation in self.store.open_invitations(connection, time.isoformat(), email=user.email):
            if self.store.company_of(connection, invitation.workspace_id) == saved.company_id:
                self.accounts.join(connection, user, invitation)
        if self.store.company_workspaces(connection, saved.company_id, user.id):
            return
        if self.store.was_removed(connection, saved.company_id, user.email):
            if self.store.has_membership(connection, user.email):
                return  # They still belong to another company, and only that one opens.
            raise Problem("removed", f"{user.email} was removed or left. Invite them to let them back in.")
        waiting = self.store.open_invitations(connection, time.isoformat(), home)
        if len(self.store.members(home, connection)) + len(waiting) >= MAX_PEOPLE:
            if self.store.has_membership(connection, user.email):
                return  # As above: there is no room here, but that must not keep them out of the other company.
            raise Problem("full", f"{user.email} could not join: a workspace has up to {MAX_PEOPLE} people.")
        self.store.add_member(connection, home, user.id, saved.role, time.isoformat())
        self.store.write_event(connection, home, ("user", user.id, ""), "member.joined", user.id, f"{user.email} as {saved.role}, by single sign-on")
