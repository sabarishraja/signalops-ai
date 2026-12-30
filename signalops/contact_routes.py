"""Routes for contacts and the do-not-contact list.

Only a person can start a search: no run does, because a search spends the customer's own Hunter credits. The audit log
says that something happened to a contact, never whose name or address it was.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .access import config_of, current, record, require_visible_account, scope_of, visible_ids
from .contacts import ContactError, Hunter, linkedin_searches, sample_people, suppression_value
from .models import Account, Contact, Record, Suppression, SuppressionInput, now
from .workflow import Workflow

DAILY_SEARCHES = 50  # For one workspace.
REPEAT_DAYS = 30
MAX_SEARCHING = 8  # On the whole server, so slow answers from Hunter cannot take every thread.
SEARCHING: set[str] = set()  # Accounts with a search on its way.
SEARCHING_LOCK = threading.Lock()

router = APIRouter()


class FindInput(Record):
    again: bool = False  # Confirms a second search within 30 days.


class ChooseInput(Record):
    chosen: bool


class LinkedInSearch(Record):
    role: str
    url: str


class ContactsView(Record):
    contacts: list[Contact]
    searched_at: str | None
    available: bool  # Whether a search can be started now.
    reason: str  # Why not, or what the last search came to. "" when there is nothing to say.
    provider: Literal["hunter", "sample"] | None
    linkedin_searches: list[LinkedInSearch]


def is_public(request: Request) -> bool:
    return config_of(request).enabled or scope_of(request).public


def hunter_of(request: Request) -> Hunter | None:
    return None if is_public(request) else request.app.state.integrations.hunter(scope_of(request).workspace_id)


def obstacle(request: Request, account: Account, hunter: Hunter | None) -> tuple[int, str] | None:
    """Why no search can be made for this account, with the status a route answers."""
    if account.mode == "demo":
        if not account.domain.endswith(".example"):
            return 409, "Simulated contacts are only for the sample companies."
    elif is_public(request):
        return 403, "Finding real contacts is off in the public demo. Sample companies have simulated contacts."
    elif not request.app.state.integrations.hunter_allowed:
        return 404, "Finding people is not available on this server. Use the LinkedIn searches below."
    elif hunter is None:
        return 404, "Hunter is not connected for this workspace. An owner can add a key in Settings."
    elif account.domain.endswith(".invalid"):
        return 409, "This account has no verified domain to search. Add its website first."
    if not account.personas:
        return 409, "No roles are suggested for this account yet. Research it first."
    return None


def view(request: Request, workflow: Workflow, account: Account, note: str = "") -> ContactsView:
    hunter = hunter_of(request) if account.mode == "live" else None
    blocked = obstacle(request, account, hunter)
    found, searched_at = workflow.store.contacts(account.id), workflow.store.contacts_searched_at(account.id)
    if not note and searched_at and not found:
        note = "No contacts are kept from the last search. Nobody matched the suggested roles, or they were removed."
    return ContactsView(
        contacts=found, searched_at=searched_at, available=blocked is None, reason=blocked[1] if blocked else note,
        provider="sample" if account.mode == "demo" else "hunter" if hunter else None,
        linkedin_searches=[LinkedInSearch(**item) for item in linkedin_searches(account)],
    )


@contextmanager
def searching(account_id: str) -> Iterator[None]:
    """One search at a time for an account. A second request is told so at once, instead of waiting and paying again."""
    with SEARCHING_LOCK:
        if account_id in SEARCHING:
            raise HTTPException(409, "A search for this account is already on its way.")
        if len(SEARCHING) >= MAX_SEARCHING:
            raise HTTPException(429, "Other contact searches are running. Try again in a moment.")
        SEARCHING.add(account_id)
    try:
        yield
    finally:
        with SEARCHING_LOCK:
            SEARCHING.discard(account_id)


def require_changeable_contact(request: Request, workflow: Workflow, contact_id: str) -> tuple[Contact, Account]:
    contact, account = require_visible_contact(request, workflow, contact_id)
    campaign = workflow.store.campaign(account.campaign_id)
    if campaign and campaign.is_sample and config_of(request).enabled:
        raise HTTPException(403, "The sample is shared by every visitor. Create your own campaign to choose its contacts.")
    return contact, account


def contact_not_found() -> HTTPException:
    return HTTPException(404, "Contact was not found.")


def require_visible_contact(request: Request, workflow: Workflow, contact_id: str) -> tuple[Contact, Account]:
    with workflow.store.connect() as connection:
        contact = workflow.store.read_contact(connection, contact_id)
        account = workflow.store.read_account(connection, contact.account_id) if contact else None
    if contact is None or account is None or account.campaign_id not in visible_ids(request, workflow):
        raise contact_not_found()
    return contact, account


def list_allowed(request: Request) -> str:
    """The workspace whose do-not-contact list this is. A demo visitor's workspace has no row to keep one for."""
    if is_public(request):
        raise HTTPException(403, "The do-not-contact list is off in the public demo.")
    return scope_of(request).workspace_id


def kind(value: str) -> str:
    return "An address" if "@" in value else "A domain"


@router.get("/api/accounts/{account_id}/contacts")
def account_contacts(account_id: str, request: Request, workflow: Workflow = Depends(current)) -> ContactsView:
    return view(request, workflow, require_visible_account(request, workflow, account_id))


@router.post("/api/accounts/{account_id}/contacts/find")
def find_contacts(account_id: str, request: Request, payload: FindInput | None = None, workflow: Workflow = Depends(current)) -> ContactsView:
    account = require_visible_account(request, workflow, account_id)
    workspace_id = scope_of(request).workspace_id
    hunter = hunter_of(request) if account.mode == "live" else None
    blocked = obstacle(request, account, hunter)
    if blocked:
        raise HTTPException(*blocked)
    if hunter is None:  # A sample account: it costs nothing and calls nobody.
        return save(request, workflow, account, sample_people(account))
    with searching(account.id):
        before = workflow.store.contacts_searched_at(account.id)
        if before and not (payload and payload.again) and datetime.fromisoformat(before) > datetime.now(UTC) - timedelta(days=REPEAT_DAYS):
            raise HTTPException(409, f"Contacts for this account were searched on {before[:10]}. Searching again can use Hunter credits again. Confirm to search anyway.")
        if not workflow.store.count_once_more("contacts:" + workspace_id, DAILY_SEARCHES):
            raise HTTPException(429, f"This workspace made {DAILY_SEARCHES} contact searches today. Try again tomorrow.")
        try:
            people = hunter.people(account, [item.role for item in account.personas])
        except ContactError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        return save(request, workflow, account, people)


def save(request: Request, workflow: Workflow, account: Account, people: list[Contact]) -> ContactsView:
    kept = workflow.store.save_contacts(scope_of(request).workspace_id, account.id, people, now())
    if kept is None:  # Deleted while Hunter was answering.
        raise HTTPException(404, "Account was not found.")
    record(request, "contact.searched", account.id, f"{account.name}, {kept} found")
    note = ""
    if not people:
        note = "Hunter lists nobody at this company whose title matches the suggested roles."
    elif not kept:
        note = "Everyone found is on your do-not-contact list."
    return view(request, workflow, account, note)


@router.post("/api/contacts/{contact_id}/choose")
def choose_contact(contact_id: str, payload: ChooseInput, request: Request, workflow: Workflow = Depends(current)) -> Contact:
    """Choose who the sequencer file is addressed to. Choosing one person takes the choice from any other."""
    account = require_changeable_contact(request, workflow, contact_id)[1]
    with workflow.store.connect(write=True) as connection:
        contact = workflow.store.read_contact(connection, contact_id)
        if contact is None:
            raise contact_not_found()
        if payload.chosen and contact.verification == "invalid":
            raise HTTPException(409, "Hunter found that this address does not work. Choose someone else.")
        workflow.store.choose_contact(connection, contact, payload.chosen)
    record(request, "contact.chosen" if payload.chosen else "contact.unchosen", contact_id, account.name)
    return contact.model_copy(update={"chosen": payload.chosen})


@router.delete("/api/contacts/{contact_id}", status_code=204)
def delete_contact(contact_id: str, request: Request, never: bool = False, workflow: Workflow = Depends(current)) -> Response:
    """Delete a contact. With `never`, their address also goes on the do-not-contact list."""
    contact, account = require_changeable_contact(request, workflow, contact_id)
    workspace_id = list_allowed(request) if never else ""
    with workflow.store.connect(write=True) as connection:
        if not workflow.store.delete_contact(connection, contact_id):
            raise contact_not_found()
        if never:
            workflow.store.suppress(connection, workspace_id, contact.email)
    record(request, "contact.deleted", contact_id, account.name + (", never to be contacted" if never else ""))
    return Response(status_code=204)


@router.get("/api/do-not-contact")
def do_not_contact(request: Request, workflow: Workflow = Depends(current)) -> list[Suppression]:
    workspace_id = list_allowed(request)
    with workflow.store.connect() as connection:
        return workflow.store.suppressions(connection, workspace_id)


@router.post("/api/do-not-contact", status_code=201)
def add_do_not_contact(payload: SuppressionInput, request: Request, workflow: Workflow = Depends(current)) -> Suppression:
    """Add an address, or a domain with everything under it, and delete the contacts it covers."""
    workspace_id = list_allowed(request)
    try:
        value = suppression_value(payload.value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    with workflow.store.connect(write=True) as connection:
        known = value in {item.value for item in workflow.store.suppressions(connection, workspace_id)}
        added = workflow.store.suppress(connection, workspace_id, value)
    if not known:
        record(request, "contact.suppressed", "", kind(value) + " was added to the do-not-contact list")
    return added


@router.delete("/api/do-not-contact", status_code=204)
def remove_do_not_contact(payload: SuppressionInput, request: Request, workflow: Workflow = Depends(current)) -> Response:
    workspace_id = list_allowed(request)
    try:
        value = suppression_value(payload.value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not workflow.store.unsuppress(workspace_id, value):
        raise HTTPException(404, "This is not on the do-not-contact list.")
    record(request, "contact.allowed", "", kind(value) + " was taken off the do-not-contact list")
    return Response(status_code=204)
