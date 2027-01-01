"""Routes for signing in, teams, API keys and the audit log."""

import csv
import io
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from . import accounts
from .access import (
    SESSION_COOKIE, accounts_config, accounts_of, actor_of, config_of, current, identity, is_operator, owned_scope, person, record,
    require_role, require_visible_draft, scope_of,
)
from .accounts import Refused
from .export import csv_value, slug
from .models import (
    ApiKey, ApiKeyInput, AuditEvent, CompanyDetails, CompanyDetailsAnswer, CompanyDetailsInput, Draft, EmailInput, Feedback, Invitation, InvitationInput,
    Member, NameInput, NewApiKey, RegisterInput, Role, RoleInput, SessionInfo, TokenInput, User, Workspace, now,
)
from .providers import normalize_domain, parse_public_url
from .public import visitor_hash
from .store import LastOwner, OwnsCompany, WorkspaceBusy
from .workflow import Workflow

router = APIRouter()
Area = Literal["campaign", "draft", "profile", "member", "key", "integrations", "workspace", "export", "company", "sso", "agent", "signal", "contact"]


def accounts_on(request: Request) -> None:
    if not accounts_config(request).enabled:
        raise HTTPException(404, "This server has no accounts. Set SIGNALOPS_ACCOUNTS=1 to turn them on.")


# ---- Signing in ----------------------------------------------------------------------------------

@router.get("/api/session")
def session(request: Request, workflow: Workflow = Depends(current)) -> dict:
    """What the page needs to know before anything else: is there sign-in here, and who is this?"""
    config, who = accounts_config(request), identity(request)
    waiting: list[Invitation] = []
    suspended: list[str] = []
    if who and who.user:
        suspended = workflow.store.suspended_companies(who.user.id)
        with workflow.store.connect() as connection:
            waiting = workflow.store.open_invitations(connection, accounts.moment().isoformat(), email=who.user.email)
    return {
        "accounts": config.enabled, "hosted": config_of(request).enabled,  # Integrations and live watches are off.
        "signups": "company" if config.companies else "open" if config.open_signups else "invite",
        "operator": is_operator(request), "suspended": suspended, "terms": config.terms.version if config.terms else "", "support": config.support_email if who else "", "user": who.user if who else None,
        "invitations": [{key: getattr(item, key) for key in ("id", "workspace_name", "role")} for item in waiting],
    }


@router.post("/api/auth/request", status_code=202, dependencies=[Depends(accounts_on)])
def request_link(payload: EmailInput, request: Request, background_tasks: BackgroundTasks) -> dict[str, bool]:
    """Ask for a sign-in link. The answer is the same whether or not the address may sign in."""
    service = accounts_of(request)
    service.limit_requests(payload.email, visitor_hash(request, config_of(request)))
    background_tasks.add_task(service.send_link, payload.email)
    return {"requested": True}


@router.post("/api/auth/register", status_code=202, dependencies=[Depends(accounts_on)])
def register(payload: RegisterInput, request: Request, background_tasks: BackgroundTasks) -> dict[str, bool]:
    """Ask to register a company. It exists once the emailed link is used. The answer is the same for a known address."""
    service = accounts_of(request)
    if not service.config.companies:
        raise HTTPException(404, "Companies cannot register on this server.")
    if problem := accounts.missing_details(payload, service.config.terms):
        raise HTTPException(422, problem)
    website = f"https://{normalize_domain(payload.website)}/"
    parse_public_url(website)  # Refuses IP addresses and internal names. Nothing is fetched.
    service.limit_requests(payload.email, visitor_hash(request, config_of(request)))
    background_tasks.add_task(service.send_registration, payload.model_copy(update={
        "website": website, "company": " ".join(payload.company.split()), "terms": payload.terms if service.config.terms else ""}))
    return {"requested": True}


@router.post("/api/auth/verify", dependencies=[Depends(accounts_on)])
def verify_link(payload: TokenInput, request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
    try:
        verified = accounts_of(request).verify(payload.token, request.headers.get("user-agent", ""))
    except Refused as exc:
        raise HTTPException(400, str(exc)) from exc
    if verified is None:
        raise HTTPException(400, "This link was already used or has expired. Ask for a new one.")
    secret, registered = verified
    if registered:
        background_tasks.add_task(accounts_of(request).announce, registered)
    response = JSONResponse({"signed_in": True})
    response.set_cookie(SESSION_COOKIE, secret, max_age=int(accounts.SESSION_LIFETIME.total_seconds()), httponly=True,
                        samesite="lax", secure=accounts_config(request).secure, path="/")
    response.background = background_tasks  # A response made here would otherwise drop them.
    return response


@router.post("/api/auth/signout", status_code=204, dependencies=[Depends(accounts_on)])
def sign_out(request: Request, workflow: Workflow = Depends(current)) -> Response:
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        workflow.store.end_session(accounts.digest(cookie))
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=accounts_config(request).secure)
    return response


# ---- The signed-in person --------------------------------------------------------------------------

@router.patch("/api/me")
def rename_me(payload: NameInput, workflow: Workflow = Depends(current), user: User = Depends(person)) -> User:
    name = " ".join(payload.name.split())
    workflow.store.rename_user(user.id, name)
    return user.model_copy(update={"name": name})


@router.get("/api/me/sessions")
def my_sessions(request: Request, workflow: Workflow = Depends(current), user: User = Depends(person)) -> list[SessionInfo]:
    who = identity(request)
    assert who
    return workflow.store.sessions(user.id, who.session, accounts.moment().isoformat())


@router.post("/api/me/sessions/end-others")
def end_other_sessions(request: Request, workflow: Workflow = Depends(current), user: User = Depends(person)) -> dict[str, int]:
    who = identity(request)
    assert who
    return {"ended": workflow.store.end_other_sessions(user.id, who.session)}


@router.delete("/api/me", status_code=204)
def delete_me(payload: EmailInput, workflow: Workflow = Depends(current), user: User = Depends(person)) -> Response:
    """Delete the account and the workspaces only this person uses. They type their address to confirm."""
    if payload.email != user.email:
        raise HTTPException(422, "Type the email address of your account to delete it.")
    try:
        workflow.store.delete_user(user.id)
    except LastOwner as exc:
        raise HTTPException(409, f"You are the only owner of: {exc}. Make someone else an owner first.") from exc
    except WorkspaceBusy as exc:
        raise HTTPException(409, "A campaign in one of your workspaces is running. Try again when it finishes.") from exc
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@router.post("/api/invitations/{invitation_id}/accept")
def accept_invitation(invitation_id: str, request: Request, workflow: Workflow = Depends(current), user: User = Depends(person)) -> Workspace:
    workspace_id = accounts_of(request).accept(invitation_id, user)
    found = workflow.store.workspace(workspace_id) if workspace_id else None
    if found is None:
        raise HTTPException(404, "This invitation has expired or was withdrawn.")
    return found


# ---- Teams -----------------------------------------------------------------------------------------

@router.get("/api/workspaces/{workspace_id}/members")
def members(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> list[Member]:
    require_role(request, workspace_id)
    return workflow.store.members(workspace_id)


def change(request: Request, workspace_id: str, user_id: str, payload: RoleInput | None) -> None:
    actor = actor_of(request)
    assert actor
    try:
        found = current(request).store.change_member(workspace_id, user_id, payload.role if payload else None, actor)
    except OwnsCompany as exc:
        raise HTTPException(409, f"{exc} owns the company. Change that in the company's main workspace.") from exc
    except LastOwner as exc:
        raise HTTPException(409, "A workspace needs an owner. Make someone else an owner first.") from exc
    if not found:
        raise HTTPException(404, "That person is not a member of this workspace.")


@router.patch("/api/workspaces/{workspace_id}/members/{user_id}", dependencies=[Depends(accounts_on)])
def change_member(workspace_id: str, user_id: str, payload: RoleInput, request: Request, workflow: Workflow = Depends(current)) -> list[Member]:
    require_role(request, workspace_id, "owner")
    change(request, workspace_id, user_id, payload)
    return workflow.store.members(workspace_id)


@router.delete("/api/workspaces/{workspace_id}/members/{user_id}", status_code=204, dependencies=[Depends(accounts_on)])
def remove_member(workspace_id: str, user_id: str, request: Request) -> Response:
    """An owner removes someone, or anyone leaves."""
    require_role(request, workspace_id, None if person(request).id == user_id else "owner")
    change(request, workspace_id, user_id, None)
    return Response(status_code=204)


@router.get("/api/workspaces/{workspace_id}/invitations", dependencies=[Depends(accounts_on)])
def invitations(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> list[Invitation]:
    require_role(request, workspace_id, "owner")
    with workflow.store.connect() as connection:
        return workflow.store.open_invitations(connection, accounts.moment().isoformat(), workspace_id)


@router.post("/api/workspaces/{workspace_id}/invitations", status_code=201, dependencies=[Depends(accounts_on)])
def invite(workspace_id: str, payload: InvitationInput, request: Request, background_tasks: BackgroundTasks) -> Invitation:
    require_role(request, workspace_id, "owner")
    service, inviter = accounts_of(request), person(request)
    try:
        invitation, link = service.invite(workspace_id, payload.email, payload.role, inviter)
    except Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    background_tasks.add_task(service.send_invitation, invitation, link, inviter)
    return invitation


@router.delete("/api/workspaces/{workspace_id}/invitations/{invitation_id}", status_code=204, dependencies=[Depends(accounts_on)])
def revoke_invitation(workspace_id: str, invitation_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    require_role(request, workspace_id, "owner")
    actor = actor_of(request)
    assert actor
    with workflow.store.connect(write=True) as connection:
        email = workflow.store.delete_invitation(connection, workspace_id, invitation_id)
        if email is None:
            raise HTTPException(404, "That invitation was already used or withdrawn.")
        workflow.store.write_event(connection, workspace_id, actor, "member.uninvited", invitation_id, email)
    return Response(status_code=204)


@router.get("/api/workspaces/{workspace_id}/keys", dependencies=[Depends(accounts_on)])
def keys(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> list[ApiKey]:
    require_role(request, workspace_id, "owner")
    return workflow.store.keys(workspace_id)


@router.post("/api/workspaces/{workspace_id}/keys", status_code=201, dependencies=[Depends(accounts_on)])
def create_key(workspace_id: str, payload: ApiKeyInput, request: Request) -> NewApiKey:
    """Make a key for one workspace. The answer holds the only copy of it."""
    require_role(request, workspace_id, "owner")
    return accounts_of(request).create_key(workspace_id, payload, person(request).id)


@router.delete("/api/workspaces/{workspace_id}/keys/{key_id}", status_code=204, dependencies=[Depends(accounts_on)])
def revoke_key(workspace_id: str, key_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    require_role(request, workspace_id, "owner")
    actor = actor_of(request)
    assert actor
    if not workflow.store.delete_key(workspace_id, key_id, actor):
        raise HTTPException(404, "That key was already revoked.")
    return Response(status_code=204)


# ---- The company's details -----------------------------------------------------------------------------

def company_in(request: Request, workspace_id: str, role: Role | None = None) -> str:
    """The registered company a workspace belongs to, for someone in that workspace."""
    require_role(request, workspace_id, role)
    company_id = current(request).store.workspace_company(workspace_id) if accounts_config(request).companies else None
    if company_id is None:
        raise HTTPException(404, "This workspace does not belong to a registered company.")
    return company_id


@router.get("/api/workspaces/{workspace_id}/company")
def company_details(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> CompanyDetailsAnswer:
    company_id, who = company_in(request, workspace_id), identity(request)
    with workflow.store.connect() as connection:
        found = workflow.store.company_details(connection, company_id) or CompanyDetails()
        main = workflow.store.main_workspace(connection, company_id)
        accepted = workflow.store.terms(connection, company_id)
        leaving, contract = workflow.store.closing(connection, company_id), workflow.store.contract(connection, company_id)
    if who is None or main not in who.roles:  # A side workspace may have the company's own customers in it.
        raise HTTPException(403, "Only people in your company's first workspace can read these details.")
    name, _ = workflow.store.company_owners(company_id)
    return CompanyDetailsAnswer(
        **found.model_dump(), **accepted.model_dump(), editable=main == workspace_id and who.roles[workspace_id] == "owner", company=name,
        contract=contract if who.roles[main] == "owner" else None,
        closes_at=leaving.closes_at if leaving else None, closed_by_operator=bool(leaving and leaving.by_operator))


@router.put("/api/workspaces/{workspace_id}/company")
def save_company_details(workspace_id: str, payload: CompanyDetailsInput, request: Request, workflow: Workflow = Depends(current)) -> CompanyDetailsAnswer:
    """Only from the company's first workspace, whose owners own the company. The log says what changed, never the values."""
    company_id, store, actor = company_in(request, workspace_id, "owner"), workflow.store, actor_of(request)
    assert actor
    with store.connect(write=True) as connection:
        if store.main_workspace(connection, company_id) != workspace_id:
            raise HTTPException(403, "Only an owner of your company's first workspace can change these details.")
        if payload.person_id not in {item.user_id for item in store.members(workspace_id, connection) if item.role == "owner"}:
            raise HTTPException(422, "Choose an owner of this workspace as the responsible person. You can make someone an owner on the Team page.")
        before = store.company_details(connection, company_id) or CompanyDetails()
        after = before.model_copy(update=payload.model_dump())
        changed = [name for name in ("industry", "size", "country") if getattr(before, name) != getattr(after, name)]
        if (before.person_id, before.name, before.job_title) != (after.person_id, after.name, after.job_title):
            changed.append("responsible person")
        if changed:
            store.write_company_details(connection, company_id, after)
            store.write_event(connection, workspace_id, actor, "workspace.company_changed", workspace_id, ", ".join(changed).capitalize())
    return company_details(workspace_id, request, workflow)


# ---- Feedback on drafts ------------------------------------------------------------------------------

def draft_label(workflow: Workflow, draft: Draft) -> str:
    account = workflow.store.account(draft.account_id)
    return f"{draft.channel.replace('_', ' ').capitalize()} to {account.name if account else 'a removed account'}"


@router.get("/api/feedback")
def feedback(request: Request, workflow: Workflow = Depends(current)) -> list[Feedback]:
    return workflow.store.feedback(scope_of(request).workspace_id)


@router.post("/api/feedback/{feedback_id}/resolve", dependencies=[Depends(accounts_on)])
def resolve_feedback(feedback_id: str, request: Request, workflow: Workflow = Depends(current)) -> Feedback:
    workspace_id = scope_of(request).workspace_id
    found = workflow.store.feedback(workspace_id, feedback_id)
    if not found:
        raise HTTPException(404, "That feedback was not found.")
    if found[0].change and not found[0].resolved_at:
        draft = require_visible_draft(request, workflow, found[0].draft_id)
        actor = actor_of(request)
        assert actor
        with workflow.store.connect(write=True) as connection:
            workflow.store.resolve_feedback(connection, feedback_id)
            workflow.store.write_event(connection, workspace_id, actor, "draft.change_resolved", draft.id, draft_label(workflow, draft))
    return workflow.store.feedback(workspace_id, feedback_id)[0]


# ---- Audit log and data ----------------------------------------------------------------------------

@router.get("/api/audit")
def audit(request: Request, limit: int = Query(50, ge=1, le=200), before: int | None = None, area: Area | None = None,
          workflow: Workflow = Depends(current)) -> list[AuditEvent]:
    return workflow.store.events(owned_scope(request).workspace_id, limit, before, area)


@router.get("/api/audit/export")
def audit_export(request: Request, workflow: Workflow = Depends(current)) -> Response:
    scope = owned_scope(request)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    fields = ("at", "actor", "action", "target_id", "summary")
    writer.writerow(fields)
    for event in workflow.store.events(scope.workspace_id, None):
        writer.writerow([csv_value(getattr(event, name)) for name in fields])
    return Response(output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="signalops-audit-log.csv"'})


@router.get("/api/workspaces/{workspace_id}/download")
def download(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> JSONResponse:
    """Everything a workspace holds, except saved tokens, for its owner to keep or take elsewhere."""
    require_role(request, workspace_id, "owner")
    body = everything_in(workspace_id, request, workflow)
    return data_file(body, slug(body["workspace"]["name"]))


def data_file(body: dict[str, Any], name: str) -> JSONResponse:
    return JSONResponse(body, headers={"Content-Disposition": f'attachment; filename="signalops-{name}-data.json"'})


def everything_in(workspace_id: str, request: Request, workflow: Workflow) -> dict[str, Any]:
    """One workspace's data. The caller has checked who asks."""
    store = workflow.store
    workspace = store.workspace(workspace_id)
    if workspace is None:
        raise HTTPException(404, "Workspace was not found.")
    ids = store.campaign_ids(workspace_id)
    found = [account for item in store.accounts(within=ids) if (account := store.account(item.id))]
    record(request, "export.downloaded", workspace_id, "All workspace data", workspace_id)
    with store.connect() as connection:
        never = store.suppressions(connection, workspace_id)
        company_id = store.company_of(connection, workspace_id)
        details = store.company_details(connection, company_id) if company_id and store.main_workspace(connection, company_id) == workspace_id else None
        accepted = store.terms(connection, company_id) if company_id and details else None
    parts = {
        "members": store.members(workspace_id), "campaigns": store.campaigns(workspace_id), "accounts": found,
        "runs": store.runs(within=ids), "seller_profiles": store.seller_profiles(workspace_id),
        "watches": [item for item in store.watches() if item.campaign_id in ids],
        "alerts": [item for campaign_id in sorted(ids) for item in store.alerts(campaign_id, limit=-1)],
        "writing_rules": [store.writing_rules(workspace_id)], "agents": store.scouts(workspace_id), "signal_marks": store.verdicts_in(ids),
        "outcomes": store.outcomes_in(ids),
        "contacts": [item for account in found for item in store.contacts(account.id)], "do_not_contact": never,
        "company_details": [details] if details else [], "terms_accepted": [accepted] if accepted and accepted.terms_version else [],
        "feedback": store.feedback(workspace_id), "audit": store.events(workspace_id, None),
    }
    return {"workspace": workspace.model_dump(), "exported_at": now()} | {
        key: [item.model_dump() for item in items] for key, items in parts.items()}  # type: ignore[attr-defined]

