"""The console of whoever runs SignalOps as a service: which companies registered, and what they may use.

`gate` lets only the operator in. These routes return account facts and counts, and the details a company gave about
itself and its responsible person. They must never return a company's work: campaigns, researched accounts, profiles,
drafts, feedback, workspace names or tokens.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from . import closing
from .access import accounts_of, current, person
from .costs import MICROS
from . import measure
from .models import Company, CompanyChange, CompanyDetail, Contract, Measure, ServiceUse, now
from .store import SERVICE
from .workflow import Workflow

router = APIRouter(prefix="/api/operator")


@router.get("/service")
def service(workflow: Workflow = Depends(current)) -> ServiceUse:
    """Live runs today and money this month, all companies together, with the most there may be."""
    with workflow.store.connect() as connection:
        return ServiceUse(
            runs_today=workflow.store.usage(connection, now()[:10], SERVICE), daily_limit=workflow.daily_limit or 0,
            month_cost=workflow.store.spent(connection, now()[:7]) / MICROS,
            month_budget=None if workflow.budget is None else workflow.budget / MICROS)


@router.get("/health")
def service_health(workflow: Workflow = Depends(current)) -> list[Measure]:
    """How long things took and what went wrong in the last seven days. Numbers only."""
    return measure.report(workflow.store)


@router.get("/companies")
def companies(workflow: Workflow = Depends(current)) -> list[Company]:
    return workflow.store.companies()


@router.get("/companies/{company_id}")
def company(company_id: str, workflow: Workflow = Depends(current)) -> CompanyDetail:
    found = workflow.store.company_detail(company_id)
    if found is None:
        raise HTTPException(404, "Company was not found.")
    return found


@router.patch("/companies/{company_id}")
def change_company(company_id: str, payload: CompanyChange, request: Request, workflow: Workflow = Depends(current)) -> CompanyDetail:
    """Suspend or reactivate a company, or set its live runs a month. The company sees the change in its audit log."""
    if not workflow.store.change_company(company_id, payload, person(request).id):
        raise HTTPException(404, "Company was not found.")
    return company(company_id, workflow)


@router.put("/companies/{company_id}/contract")
def save_contract(company_id: str, payload: Contract, request: Request, workflow: Workflow = Depends(current)) -> CompanyDetail:
    """What a company bought. Its owners see it, and nothing stops by itself on the last day."""
    if not closing.save_contract(workflow.store, company_id, payload, person(request).id):
        raise HTTPException(404, "Company was not found.")
    return company(company_id, workflow)


@router.post("/companies/{company_id}/close")
def close_company(company_id: str, request: Request, background_tasks: BackgroundTasks, workflow: Workflow = Depends(current)) -> CompanyDetail:
    """For a customer who asks by email, or a contract that is over. It has the same seven days."""
    company(company_id, workflow)
    due_at = closing.schedule(workflow.store, company_id, ("operator", person(request).id, ""))
    if due_at is None:
        raise HTTPException(409, "This company is closing already.")
    background_tasks.add_task(closing.tell_scheduled, accounts_of(request), company_id, due_at, "SignalOps")
    return company(company_id, workflow)


@router.delete("/companies/{company_id}/close")
def keep_company(company_id: str, request: Request, background_tasks: BackgroundTasks, workflow: Workflow = Depends(current)) -> CompanyDetail:
    company(company_id, workflow)
    if not workflow.store.keep_company(company_id, ("operator", person(request).id, "")):
        raise HTTPException(409, "This company is not closing.")
    background_tasks.add_task(closing.tell_kept, accounts_of(request), company_id)
    return company(company_id, workflow)
