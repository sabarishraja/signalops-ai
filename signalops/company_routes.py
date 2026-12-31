"""Leaving: an owner closes their whole company, keeps it after all, or downloads everything in it first."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from . import closing
from .access import accounts_of, actor_of, current, person
from .account_routes import company_details, company_in, data_file, everything_in
from .export import slug
from .models import CloseInput, CompanyDetailsAnswer, now
from .workflow import Workflow

router = APIRouter(prefix="/api/workspaces/{workspace_id}/company")


def owned_company(request: Request, workspace_id: str) -> str:
    """The company, for a signed-in owner of its first workspace. A key could not undo what it did, so it may not ask."""
    company_id = company_in(request, workspace_id)
    person(request)
    with current(request).store.connect() as connection:
        main = current(request).store.main_workspace(connection, company_id)
    company_in(request, workspace_id, "owner")
    if main != workspace_id:
        raise HTTPException(403, "Only an owner of your company's first workspace can do that, from that workspace.")
    return company_id


@router.post("/close")
def close(workspace_id: str, payload: CloseInput, request: Request, background_tasks: BackgroundTasks,
          workflow: Workflow = Depends(current)) -> CompanyDetailsAnswer:
    """Delete the company in seven days. Until then it works as before, and an owner can keep it."""
    company_id, user, actor = owned_company(request, workspace_id), person(request), actor_of(request)
    assert actor
    name, _ = workflow.store.company_owners(company_id)
    if payload.company.casefold() != name.casefold():
        raise HTTPException(422, f"Type your company's name to confirm: {name}")
    due_at = closing.schedule(workflow.store, company_id, actor)
    if due_at is None:
        raise HTTPException(409, "Your company is closing already.")
    background_tasks.add_task(closing.tell_scheduled, accounts_of(request), company_id, due_at, user.name or user.email)
    return company_details(workspace_id, request, workflow)


@router.delete("/close")
def keep(workspace_id: str, request: Request, background_tasks: BackgroundTasks, workflow: Workflow = Depends(current)) -> CompanyDetailsAnswer:
    company_id, actor = owned_company(request, workspace_id), actor_of(request)
    assert actor
    if not workflow.store.keep_company(company_id, actor):
        with workflow.store.connect() as connection:
            found = workflow.store.closing(connection, company_id)
        if found:
            raise HTTPException(403, "SignalOps scheduled this, so only SignalOps can change it. Write to us.")
        raise HTTPException(409, "Your company is not closing.")
    background_tasks.add_task(closing.tell_kept, accounts_of(request), company_id)
    return company_details(workspace_id, request, workflow)


@router.get("/download")
def download_company(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> JSONResponse:
    """Every workspace of the company in one file, except saved tokens."""
    company_id, store = owned_company(request, workspace_id), workflow.store
    found = store.companies(company_id)[0]
    with store.connect() as connection:
        contract, spaces = store.contract(connection, company_id), store.spaces_of(connection, company_id)
    body = {"company": {"name": found.name, "website": found.website, "registered_at": found.created_at,
                        "contract": contract.model_dump(mode="json") if contract else None},
            "exported_at": now(), "workspaces": [everything_in(item, request, workflow) for item in spaces]}
    return data_file(body, f"{slug(found.name)}-company")
