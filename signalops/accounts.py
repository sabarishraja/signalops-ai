"""People and sign-in. Off unless SIGNALOPS_ACCOUNTS=1; see docs/superpowers/specs/2026-12-24-accounts-teams-design.md.

Sign-in is a link sent by email. Links, sessions and API keys are random values, and only their SHA-256 hashes are
stored, so a copied database signs nobody in.
"""

import hashlib
import os
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

from .mailer import Mailer, safe_name
from .models import ApiKeyInput, CompanyDetails, Invitation, NewApiKey, RegisterInput, Role, User, normal_email
from .public import LimitExceeded, _flag, _number
from .store import DEFAULT_WORKSPACE, Store
from .terms import Terms

LINK_LIFETIME = timedelta(minutes=15)
INVITATION_LIFETIME = timedelta(days=7)
REGISTRATION_LIFETIME = timedelta(hours=24)
SESSION_LIFETIME = timedelta(days=30)
SHORT_SESSION = timedelta(hours=24)  # For single sign-on, so turning someone off at the provider takes effect within a day.
PER_ADDRESS_HOURLY = 5
PER_PLACE_HOURLY = 30
MAX_PEOPLE = 50  # Members and open invitations of one workspace.
INVITATIONS_DAILY = 50
KEY_PREFIX = "so_"


def moment() -> datetime:
    return datetime.now(UTC)


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def missing_details(payload: RegisterInput, terms: Terms | None = None) -> str:
    """What a new registration still has to say, in words for the person. "" when it is complete."""
    asked = (("industry", payload.industry), ("company size", payload.size), ("country", payload.country), ("full name", payload.name),
             ("job title", payload.job_title))
    missing = [name for name, value in asked if not value]
    if missing:
        return f"Fill in your {' and '.join(filter(None, (', '.join(missing[:-1]), missing[-1])))}."
    if not payload.confirmed:
        return "Confirm that you are allowed to register this company and are responsible for its account."
    return "Read and accept the terms. If they changed while you were here, load the page again." if terms and payload.terms != terms.version else ""


class Refused(Exception):
    """Something a team rule does not allow, in words for the person."""


@dataclass(frozen=True)
class AccountsConfig:
    enabled: bool
    base_url: str = ""
    owner_email: str = ""
    open_signups: bool = False
    companies: bool = False  # Companies register, and owner_email is the operator who runs the service.
    company_runs: int = 25  # Live runs a month a new company starts with.
    service_daily: int = 20  # Live runs a UTC day for all of them together. 0 pauses live research.
    support_email: str = ""  # Shown to customers, and on the public pages.
    terms: Terms | None = None  # What a company accepts when it registers.
    daily_runs: int = 10
    public: bool = False
    mailer: Mailer | None = field(default=None, repr=False)

    @property
    def secure(self) -> bool:
        return self.base_url.startswith("https://")

    @classmethod
    def from_env(cls) -> "AccountsConfig":
        support = os.getenv("SIGNALOPS_SUPPORT_EMAIL", "").strip()
        try:
            support = support and normal_email(support)
        except ValueError as exc:
            raise RuntimeError("SIGNALOPS_SUPPORT_EMAIL is not an email address.") from exc
        if not _flag("SIGNALOPS_ACCOUNTS"):
            return cls(enabled=False, support_email=support)
        base = os.getenv("SIGNALOPS_BASE_URL", "").strip().rstrip("/")
        parts = urlsplit(base)
        if not parts.hostname:
            raise RuntimeError("SIGNALOPS_BASE_URL is required when SIGNALOPS_ACCOUNTS=1: sign-in links point there.")
        local = parts.hostname in ("localhost", "127.0.0.1", "::1")
        if parts.scheme != "https" and not (local and parts.scheme == "http"):
            raise RuntimeError("SIGNALOPS_BASE_URL must be an https address, except on localhost.")
        signups = os.getenv("SIGNALOPS_SIGNUPS", "").strip().casefold() or "invite"
        if signups not in ("invite", "open", "company"):
            raise RuntimeError("SIGNALOPS_SIGNUPS is either invite or open, or company to run SignalOps as a service.")
        if signups == "company" and _flag("SIGNALOPS_PUBLIC"):
            raise RuntimeError("SIGNALOPS_SIGNUPS=company cannot run with SIGNALOPS_PUBLIC=1: turn the public demo off.")
        owner = os.getenv("SIGNALOPS_OWNER_EMAIL", "").strip()
        if not owner and signups == "company":
            raise RuntimeError("SIGNALOPS_OWNER_EMAIL is required when companies register: that person runs the service.")
        if not owner and signups == "invite":
            raise RuntimeError("SIGNALOPS_OWNER_EMAIL is required when sign-ups are by invitation: that person invites the rest.")
        if owner:
            try:
                owner = normal_email(owner)
            except ValueError as exc:
                raise RuntimeError("SIGNALOPS_OWNER_EMAIL is not an email address.") from exc
        return cls(enabled=True, base_url=base, owner_email=owner, open_signups=signups == "open",
                   companies=signups == "company", company_runs=_number("SIGNALOPS_COMPANY_RUNS", 25),
                   service_daily=_number("SIGNALOPS_SERVICE_DAILY_RUNS", 20),
                   support_email=support, terms=Terms.from_env() if signups == "company" else None,
                   daily_runs=_number("SIGNALOPS_ACCOUNT_DAILY_RUNS", 10), public=_flag("SIGNALOPS_PUBLIC"),
                   mailer=Mailer.from_env(local))


class Accounts:
    def __init__(self, store: Store, config: AccountsConfig) -> None:
        self.store = store
        self.config = config

    # ---- Sign-in ---------------------------------------------------------------------------

    def limit_requests(self, email: str, place: str) -> None:
        """Count one request against the address and the place it came from (a salted hash). Every address counts, known or not, so
        reaching a limit says nothing about who has an account."""
        hour = moment().strftime("%Y-%m-%dT%H")
        limits = (("signin-place:" + place[:32], PER_PLACE_HOURLY), ("signin:" + digest(email)[:32], PER_ADDRESS_HOURLY))
        with self.store.connect(write=True) as connection:
            for key, limit in limits:
                if self.store.usage(connection, hour, key) >= limit:
                    raise LimitExceeded("Too many sign-in emails were requested. Try again in an hour.")
            for key, _ in limits:
                self.store.add_usage(connection, hour, key)

    def forget_expired(self) -> None:
        """Delete expired links, sessions and unfinished registrations, with the names and addresses in them."""
        with self.store.connect(write=True) as connection:
            self.store.purge_expired(connection, moment().isoformat())

    def send_link(self, email: str) -> None:
        """Email a sign-in link, if this address may sign in. Runs after the response, so timing reveals nothing."""
        with self.store.connect(write=True) as connection:
            self.store.purge_expired(connection, moment().isoformat())
            if not self._may_sign_in(connection, email) or self.requires_sso(connection, email):
                return
            link = self._link(connection, email, LINK_LIFETIME)
        assert self.config.mailer
        self.config.mailer.send(email, "Sign in to SignalOps", (
            f"Open this link to sign in to SignalOps:\n\n{link}\n\n"
            "It works once, for 15 minutes. If you did not ask for it, ignore this email.\n"))

    def send_registration(self, payload: RegisterInput) -> None:
        """Email the link that finishes a registration. The company is made only when the link is used, so nobody can
        register with an address that is not theirs."""
        with self.store.connect(write=True) as connection:
            self.store.purge_expired(connection, moment().isoformat())
            link = self._link(connection, payload.email, REGISTRATION_LIFETIME, payload)
        name = safe_name(payload.company, "your company")
        assert self.config.mailer
        self.config.mailer.send(payload.email, f"Finish registering {name} on SignalOps", (
            f"Open this link to finish registering {name} on SignalOps:\n\n{link}\n\n"
            "It works once, for 24 hours. If you did not ask for it, ignore this email and nothing is created.\n"))

    def announce(self, payload: RegisterInput) -> None:
        """Tell the operator that a company registered."""
        suspended = self.store.registrant_is_suspended(payload.email)
        assert self.config.mailer
        self.config.mailer.send(self.config.owner_email, f"{safe_name(payload.company, 'A company')} registered on SignalOps", (
            f"Company: {safe_name(payload.company, '(looks like a link, see the console)')}\nWebsite: {payload.website}\n"
            f"Registered by: {safe_name(payload.name, '(name left out)')} <{payload.email}>\n\n"
            + ("It starts suspended, because a suspended company closed with this address.\n\n" if suspended else "") +
            f"See it in the console:\n\n{self.config.base_url}/app#companies\n"))

    def _link(self, connection: sqlite3.Connection, email: str, lifetime: timedelta, registration: RegisterInput | None = None) -> str:
        token = secrets.token_urlsafe(32)
        expires_at = (moment() + lifetime).isoformat()
        self.store.add_link(connection, digest(token), email, expires_at)
        if registration:
            self.store.add_registration(connection, digest(token), registration, expires_at)
        return f"{self.config.base_url}/signin#token={token}"

    def _may_sign_in(self, connection: sqlite3.Connection, email: str) -> bool:
        return (self.config.open_signups or email == self.config.owner_email
                or self.store.has_membership(connection, email)
                or bool(self.store.open_invitations(connection, moment().isoformat(), email=email)))

    def requires_sso(self, connection: sqlite3.Connection, email: str) -> bool:
        """True when this address's company takes no emailed links. The operator is never bound by a customer's setting.
        A suspended company's requirement stays, or an emailed link would outlast the suspension. Someone who also
        belongs to another, active company may use a link meanwhile, for as short a session as single sign-on gives."""
        if not self.config.companies or email == self.config.owner_email:
            return False
        found = self.store.sso_for(connection, email.rpartition("@")[2])
        if found is None or not found[0].required:
            return False
        return found[1] or not self.store.belongs_to_active(connection, email)

    def verify(self, token: str, agent: str) -> tuple[str, RegisterInput | None] | None:
        """Use a link once: returns a new session's secret and the company it registered, if any; or None. One
        transaction, so two uses cannot both win. Raises Refused when the address must use single sign-on."""
        time = moment()
        with self.store.connect(write=True) as connection:
            email = self.store.take_link(connection, digest(token), time.isoformat())
            asked = self.store.take_registration(connection, digest(token)) if self.config.companies else None
            if email is None or not (asked or self._may_sign_in(connection, email)):
                return None
            if self.requires_sso(connection, email):
                raise Refused("Your company requires single sign-on. Enter your work email to continue with it.")
            user = self.store.ensure_user(connection, email, time.isoformat())
            for invitation in self.store.open_invitations(connection, time.isoformat(), email=email):
                self.join(connection, user, invitation)
            if email == self.config.owner_email and not self.config.public:
                self.store.add_member(connection, DEFAULT_WORKSPACE, user.id, "owner", time.isoformat())
            if asked and self.store.has_company(connection, user.id):
                asked = None  # They registered before: this link just signs them in.
            if asked:
                self._register(connection, user, asked)
            elif not self.config.companies and not self.store.roles(connection, user.id):
                workspace_id = str(uuid4())
                self.store.add_workspace(connection, workspace_id, "My workspace", time.isoformat())
                self.store.add_member(connection, workspace_id, user.id, "owner", time.isoformat())
                self.store.write_event(connection, workspace_id, ("user", user.id, ""), "workspace.created", workspace_id, "My workspace")
            found = self.store.sso_for(connection, email.rpartition("@")[2]) if self.config.companies else None
            lifetime = SHORT_SESSION if found and found[0].required and email != self.config.owner_email else SESSION_LIFETIME
            session = secrets.token_urlsafe(32)
            self.store.add_session(connection, digest(session), user.id, time.isoformat(), (time + lifetime).isoformat(), agent[:200])
        return session, asked

    def _register(self, connection: sqlite3.Connection, user: User, payload: RegisterInput) -> None:
        """A company, its first workspace, and the person as that workspace's owner."""
        time, company_id, workspace_id = moment().isoformat(), str(uuid4()), str(uuid4())
        self.store.add_company(connection, company_id, payload, self.config.company_runs, user.id, time)
        if payload.confirmed:  # Not a registration from before we asked: nobody confirmed that one.
            self.store.write_company_details(connection, company_id, CompanyDetails(
                industry=payload.industry, size=payload.size, country=payload.country, name=payload.name, job_title=payload.job_title,
                person_id=user.id, confirmed_at=time))
        if payload.terms:
            self.store.write_terms(connection, company_id, payload.terms, time, user.id)
        self.store.carry_suspension(connection, company_id, user.email)
        self.store.carry_allowance(connection, company_id, payload.website, user.email, self.config.company_runs)
        self.store.add_workspace(connection, workspace_id, payload.company, time, company_id)
        self.store.add_member(connection, workspace_id, user.id, "owner", time)
        if payload.name and not user.name:
            self.store.name_user(connection, user.id, payload.name)
        self.store.write_event(connection, workspace_id, ("user", user.id, ""), "workspace.created", workspace_id, payload.company)

    def join(self, connection: sqlite3.Connection, user: User, invitation: Invitation) -> None:
        self.store.add_member(connection, invitation.workspace_id, user.id, invitation.role, moment().isoformat())
        self.store.delete_invitation(connection, invitation.workspace_id, invitation.id)
        self.store.forget_removal(connection, invitation.workspace_id, user.email)
        self.store.write_event(connection, invitation.workspace_id, ("user", user.id, ""), "member.joined", user.id,
                               f"{user.email} as {invitation.role}")

    # ---- Teams -----------------------------------------------------------------------------

    def invite(self, workspace_id: str, email: str, role: Role, inviter: User) -> tuple[Invitation, str]:
        """Record an invitation and return it with its sign-in link, for `send_invitation`."""
        time = moment()
        with self.store.connect(write=True) as connection:
            people = self.store.members(workspace_id, connection)
            if any(item.email == email for item in people):
                raise Refused(f"{email} is already a member. Change their role in the list.")
            waiting = [item for item in self.store.open_invitations(connection, time.isoformat(), workspace_id) if item.email != email]
            if len(people) + len(waiting) >= MAX_PEOPLE:
                raise Refused(f"A workspace has up to {MAX_PEOPLE} people, counting open invitations.")
            day, key = time.date().isoformat(), "invitations:" + workspace_id
            if self.store.usage(connection, day, key) >= INVITATIONS_DAILY:
                raise LimitExceeded(f"This workspace has sent today's {INVITATIONS_DAILY} invitations. Try again tomorrow.")
            self.store.add_usage(connection, day, key)
            invitation = self.store.save_invitation(connection, workspace_id, email, role, inviter.id, time.isoformat(),
                                                    (time + INVITATION_LIFETIME).isoformat())
            self.store.write_event(connection, workspace_id, ("user", inviter.id, ""), "member.invited", invitation.id, f"{email} as {role}")
            single = self.requires_sso(connection, email)
            link = f"{self.config.base_url}/signin" if single else self._link(connection, email, INVITATION_LIFETIME)
        return invitation, link

    def send_invitation(self, invitation: Invitation, link: str, inviter: User) -> None:
        assert self.config.mailer
        name = safe_name(invitation.workspace_name)
        ability = "You can read everything in it and leave feedback on drafts." if invitation.role == "viewer" else "You can work in it with the team."
        how = "It works once, for 7 days." if "#" in link else "Sign in there with your company's single sign-on within 7 days."
        self.config.mailer.send(invitation.email, f"{inviter.email} invited you to {name} on SignalOps", (
            f"{inviter.email} invited you to {name} on SignalOps. {ability}\n\nOpen this link to join:\n\n{link}\n\n"
            f"{how} If you do not know the sender, ignore this email.\n"))

    def send_request_notice(self, workspace_id: str, author: User, label: str) -> None:
        """Tell the owners that someone asked for a change, at most once an hour for each workspace. The request's
        words stay in the app, behind sign-in."""
        hour, key = moment().strftime("%Y-%m-%dT%H"), "request-notice:" + workspace_id
        owners = [item.email for item in self.store.members(workspace_id) if item.role == "owner" and item.user_id != author.id]
        if not owners:
            return
        with self.store.connect(write=True) as connection:
            if self.store.usage(connection, hour, key):
                return
            self.store.add_usage(connection, hour, key)
        assert self.config.mailer
        for email in owners:
            self.config.mailer.send(email, f"{author.email} asked for a change on SignalOps", (
                f"{author.email} asked for a change to this draft:\n\n{label}\n\nIt cannot be approved until your team resolves the request. "
                f"Read it in the review queue:\n\n{self.config.base_url}/app#review\n\n"
                "There may be more requests. You get at most one of these emails an hour for each workspace.\n"))

    def accept(self, invitation_id: str, user: User) -> str | None:
        """Join a workspace while already signed in. Only the invited address can."""
        with self.store.connect(write=True) as connection:
            for invitation in self.store.open_invitations(connection, moment().isoformat(), email=user.email):
                if invitation.id == invitation_id:
                    self.join(connection, user, invitation)
                    return invitation.workspace_id
        return None

    def create_key(self, workspace_id: str, payload: ApiKeyInput, user_id: str) -> NewApiKey:
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        created = NewApiKey(id=str(uuid4()), created_at=moment().isoformat(), key=key, **payload.model_dump())
        with self.store.connect(write=True) as connection:
            self.store.add_key(connection, workspace_id, created, digest(key), user_id)
            self.store.write_event(connection, workspace_id, ("user", user_id, ""), "key.created", created.id, f"{created.name} ({created.role})")
        return created
