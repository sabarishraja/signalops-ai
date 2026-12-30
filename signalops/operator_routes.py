"""The console of whoever runs SignalOps as a service: which companies registered, and what they may use.

`gate` lets only the operator in. These routes return account facts and counts, and the details a company gave about
itself and its responsible person. They must never return a company's work: campaigns, researched accounts, profiles,
drafts, feedback, workspace names or tokens.
"""

from fastapi import APIRouter, Depends, HTTPException, Request

from .access import current, person
from .costs import MICROS
from . import measure
from .models import Company, CompanyChange, CompanyDetail, Measure, ServiceUse, now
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
