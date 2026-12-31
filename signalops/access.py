"""Who is asking, and what they may see and change. Every route's permission is decided here.

A request has an identity (a signed-in person, an API key, or nobody) and a scope (one workspace and the caller's role
in it). Without accounts, a local install is one trusted user, and the public demo gives each visitor a workspace.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from fastapi import HTTPException, Request

from . import accounts, public
from .accounts import Accounts, AccountsConfig
from .models import Account, Campaign, Draft, Role, User
from .public import PublicConfig, visitor_hash
from .store import DEFAULT_WORKSPACE, Actor, visitor_workspace
from .workflow import Workflow

WORKSPACE_HEADER = "x-signalops-workspace"
WORKSPACE_COOKIE = "signalops_workspace"
SESSION_COOKIE = "signalops_session"
# Routes that answer without a session on a private server.
OPEN_PATHS = frozenset({"/api/health", "/api/ready", "/api/public", "/api/session", "/api/auth/register", "/api/auth/request",
                        "/api/auth/verify", "/api/auth/signout", "/api/auth/sso/lookup", "/api/auth/sso/start",
                        "/api/auth/sso/callback", "/api/try-line"})
READ = ("GET", "HEAD", "OPTIONS")
VIEWER_MAY = "/api/drafts/{draft_id}/feedback"  # The one change a viewer may make to a workspace.
LOG = logging.getLogger("signalops.access")


def current(request: Request) -> Workflow:
    return request.app.state.workflow


def config_of(request: Request) -> PublicConfig:
    return request.app.state.public


def accounts_of(request: Request) -> Accounts:
    return request.app.state.accounts


def accounts_config(request: Request) -> AccountsConfig:
    return accounts_of(request).config


@dataclass(frozen=True)
class Identity:
    roles: dict[str, Role]  # Workspace id to role, oldest membership first.
    actor: Actor
    user: User | None = None  # None for an API key.
    session: str = field(default="", repr=False)


def identity(request: Request) -> Identity | None:
    """The signed-in person or API key behind a request. Read once per request."""
    if not accounts_config(request).enabled:
        return None
    if not hasattr(request.state, "identity"):
        request.state.identity = _identify(request)
    return request.state.identity


def _identify(request: Request) -> Identity | None:
    store, time = current(request).store, accounts.moment().isoformat()
    header = request.headers.get("authorization")
    if header:  # A wrong key is an error, never a quiet fallback to the cookie or the public demo.
        scheme, _, secret = header.partition(" ")
        found = store.key_holder(accounts.digest(secret.strip()), time) if scheme.casefold() == "bearer" else None
        if found is None:
            raise HTTPException(401, "This API key is not valid. An owner can make a new one on the Team page.")
        key, workspace_id = found
        if store.is_suspended(workspace_id):
            raise HTTPException(403, "This company's access to SignalOps is suspended.")
        return Identity({workspace_id: key.role}, ("key", key.id, key.name))
    cookie = request.cookies.get(SESSION_COOKIE)
    if not cookie:
        return None
    session = accounts.digest(cookie)
    user = store.session_user(session, time)
    if user is None:
        return None
    with store.connect() as connection:
        return Identity(store.roles(connection, user.id), ("user", user.id, ""), user, session)


@dataclass(frozen=True)
class Scope:
    """The workspace a request works in. An anonymous visitor to the public demo has their own, and shares the sample."""

    workspace_id: str
    public: bool  # An anonymous visitor to the public demo.
    visitor: str | None = None
    role: Role = "owner"

    def sees(self, campaign: Campaign) -> bool:
        return campaign.workspace_id == self.workspace_id or (self.public and campaign.is_sample)


def scope_of(request: Request) -> Scope:
    if not hasattr(request.state, "scope"):
        request.state.scope = _scope(request)
    scope: Scope = request.state.scope
    if scope.role == "viewer" and request.method not in READ and getattr(request.scope.get("route"), "path", "") != VIEWER_MAY:
        raise HTTPException(403, "You can view this workspace but not change it. Ask an owner for access.")
    return scope


def _scope(request: Request) -> Scope:
    config, who = config_of(request), identity(request)
    # Header first (each dashboard tab sends its own), then ?workspace= (download links), then the cookie (first load).
    named = request.headers.get(WORKSPACE_HEADER) or request.query_params.get("workspace")
    remembered = request.cookies.get(WORKSPACE_COOKIE)
    if who is not None:
        if named:
            if named not in who.roles:
                raise HTTPException(404, "Workspace was not found. Choose another workspace.")
            return Scope(named, False, role=who.roles[named])
        if not who.roles:
            raise HTTPException(403, "You are not in a workspace. Ask the person who invited you for access.")
        chosen = remembered if remembered in who.roles else next(iter(who.roles))
        return Scope(chosen, False, role=who.roles[chosen])
    if config.enabled:  # The header and cookie are ignored: a visitor has exactly one workspace.
        visitor = visitor_hash(request, config)
        return Scope(visitor_workspace(visitor), True, visitor, "member")
    if accounts_config(request).enabled:
        raise HTTPException(401, "Sign in to use SignalOps.")
    chosen = named or remembered or DEFAULT_WORKSPACE
    if chosen != DEFAULT_WORKSPACE and not current(request).store.has_workspace(chosen):
        raise HTTPException(404, "Workspace was not found. Choose another workspace.")
    return Scope(chosen, False)


def gate(request: Request) -> None:
    """Runs before every route, and before its body is read, so a new route cannot forget to check.

    It requires a session on a private server and stops a viewer's changes. Rules about one workspace's own settings
    are in `require_role`, which this calls for every change under /api/workspaces/{workspace_id}.
    """
    path = request.url.path
    if path.startswith("/api/operator/") and not is_operator(request):  # First: closed in every mode but service.
        signed_out = accounts_config(request).enabled and identity(request) is None
        raise HTTPException(401 if signed_out else 403, "Sign in to use SignalOps." if signed_out else "Only the operator of this service can do that.")
    if not accounts_config(request).enabled or not path.startswith("/api/") or path in OPEN_PATHS:
        return
    who = identity(request)
    if who is None:
        if config_of(request).enabled:
            return  # The anonymous demo.
        raise HTTPException(401, "Sign in to use SignalOps.")
    if path.startswith("/api/operator/"):
        return
    if path == "/api/me" or path.startswith(("/api/me/", "/api/invitations/")):
        person(request)
        return
    if request.method in READ:
        return
    workspace_id = request.path_params.get("workspace_id")
    if workspace_id is not None:
        leaving = who.user is not None and request.path_params.get("user_id") == who.user.id and request.method == "DELETE"
        require_role(request, workspace_id, None if leaving else "owner")
    elif path == "/api/workspaces":
        if not may_create_workspace(request):
            raise HTTPException(403, "Only a member or an owner can create a workspace.")
    else:
        scope_of(request)


def is_operator(request: Request) -> bool:
    """The signed-in person who runs this service for other companies."""
    who, config = identity(request), accounts_config(request)
    return config.companies and who is not None and who.user is not None and who.user.email == config.owner_email


def person(request: Request) -> User:
    """The signed-in person. An API key is not one."""
    who = identity(request)
    if who is None:
        raise HTTPException(401, "Sign in first.")
    if who.user is None:
        raise HTTPException(403, "An API key cannot do this. Sign in instead.")
    return who.user


def may_create_workspace(request: Request) -> bool:
    who = identity(request)
    if who is None:
        return not config_of(request).enabled
    # Someone removed from every workspace, or a client who only views, must not keep a foothold on a private server.
    return who.user is not None and (accounts_config(request).open_signups or bool({"owner", "member"} & set(who.roles.values())))


def require_role(request: Request, workspace_id: str, role: Role | None = None) -> None:
    """The caller must belong to the workspace, and own it when `role` is "owner". Otherwise 404 or 403."""
    who = identity(request)
    if who is None:
        if config_of(request).enabled:
            raise HTTPException(403, "The public demo gives each visitor one workspace. Sign in or self-host SignalOps for client workspaces.")
        if not current(request).store.has_workspace(workspace_id):
            raise HTTPException(404, "Workspace was not found.")
        return
    if workspace_id not in who.roles:
        raise HTTPException(404, "Workspace was not found.")
    if role == "owner" and who.roles[workspace_id] != "owner":
        raise HTTPException(403, "Only an owner of this workspace can do that.")


def owned_scope(request: Request) -> Scope:
    """The current workspace, which the caller must own."""
    scope = scope_of(request)
    if scope.role != "owner":
        raise HTTPException(403, "Only an owner of this workspace can do that.")
    return scope


def actor_of(request: Request) -> Actor | None:
    """Who to name in the audit log. None for demo visitors, who are not recorded."""
    who = identity(request)
    if who is not None:
        return who.actor
    return None if config_of(request).enabled else ("local", "", "")


def record(request: Request, action: str, target_id: str, summary: str, workspace_id: str | None = None) -> None:
    """Add to the workspace's audit log."""
    actor = actor_of(request)
    if actor is None:
        return
    store = current(request).store
    workspace_id = workspace_id or scope_of(request).workspace_id
    with store.connect(write=True) as connection:
        store.write_event(connection, workspace_id, actor, action, target_id, summary)


def visible_ids(request: Request, workflow: Workflow) -> set[str]:
    """Ids of the campaigns this request may see."""
    scope = scope_of(request)
    return workflow.store.campaign_ids(scope.workspace_id, include_sample=scope.public)


def require_visible_account(request: Request, workflow: Workflow, account_id: str) -> Account:
    account = workflow.store.account(account_id)
    if account is None or account.campaign_id not in visible_ids(request, workflow):
        raise HTTPException(404, "Account was not found.")
    return account


def require_visible_draft(request: Request, workflow: Workflow, draft_id: str) -> Draft:
    """A draft whose campaign this request may see and change; anything else looks absent."""
    with workflow.store.connect() as connection:
        draft = workflow.store.read_draft(connection, draft_id)
        account = workflow.store.read_account(connection, draft.account_id) if draft else None
    if draft is None or account is None or account.campaign_id not in visible_ids(request, workflow):
        raise HTTPException(404, "Draft was not found.")
    return draft


def require_changeable_draft(request: Request, workflow: Workflow, draft_id: str) -> Draft:
    """A draft this request may change. Nobody changes the sample every demo visitor reads."""
    draft = require_visible_draft(request, workflow, draft_id)
    account = workflow.store.account(draft.account_id)
    campaign = workflow.store.campaign(account.campaign_id) if account else None
    if campaign and campaign.is_sample and config_of(request).enabled:
        raise HTTPException(403, "The sample is shared by every visitor. Make your own copy to edit and approve its drafts.")
    return draft


def allowance(request: Request) -> tuple[str, int] | None:
    """Whose daily live runs a request uses, and how many they get. None on a server the owner runs for themselves."""
    config = config_of(request)
    if not config.enabled:
        return None
    scope = scope_of(request)
    if scope.visitor:
        return scope.visitor, config.visitor_daily
    # Counted against the workspace's first owner, so making more workspaces does not buy more runs.
    owner = next((item.user_id for item in current(request).store.members(scope.workspace_id) if item.role == "owner"), scope.workspace_id)
    return "customer:" + owner, accounts_config(request).daily_runs


@dataclass
class Charge:
    keep: bool = False  # Set when money was spent although the action failed.


@contextmanager
def paid_action(request: Request, workflow: Workflow, live: bool = True, queued: bool = False) -> Iterator[Charge]:
    """Live actions spend search and model credits, so public mode limits them.

    A run is reserved atomically before the action and refunded if the action fails, so parallel requests cannot
    exceed the daily limits. The workspace's monthly limit applies everywhere; for a queued run it is taken in
    `Workflow.enqueue`, which scheduled checks use too.
    """
    workspace_id = scope_of(request).workspace_id
    share = allowance(request) if live else None
    monthly = live and not queued
    with workflow.store.connect(write=True) as connection:
        if monthly:
            day = workflow.spend(connection, workspace_id)
        if share:
            public.reserve(connection, config_of(request), *share)
    charge = Charge()
    try:
        yield charge
    except BaseException:
        if charge.keep:
            raise
        with workflow.store.connect(write=True) as connection:
            if monthly:
                workflow.store.return_live_run(connection, workspace_id, day)
            if share:
                public.refund(connection, share[0])
        raise
