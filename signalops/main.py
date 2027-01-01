"""HTTP entry point for the SignalOps AI local application."""

import asyncio
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from html import escape
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from anyio import CapacityLimiter, to_thread
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from typing_extensions import TypedDict

from . import alerts as operator_alerts
from . import (
    account_routes, agent_routes, agents, closing, company_routes, contact_routes, costs, crew, crm, measure, monitor, notify, offsite, operator_routes, outcome_routes, profiles, providers, public, report, retention, sso_routes,
    style_routes, tryline, update_routes, updates,
)
from .access import (
    accounts_config, accounts_of, actor_of, allowance, config_of, current, gate, identity, may_create_workspace, paid_action, person, record,
    require_changeable_draft, require_role, require_visible_account, require_visible_draft, scope_of, visible_ids,
)
from .account_routes import accounts_on, draft_label
from .accounts import Accounts, AccountsConfig
from .export import EXPORT_FIELDS, SEQUENCER_FIELDS, csv_file, sequencer_row, slug
from .health import Readiness
from .integrations import Integrations, VaultMissing, token_fingerprint
from .models import (
    ProductInput, Account, AccountSummary, Alert, AlertsRead, BudgetInput, Campaign, CampaignInput, CrmSync, Draft, DraftEdit,
    Feedback, FeedbackInput, ImportInput, IntegrationsInput, ResetResult, ReviewAccount, Run, SellerEdit, SellerProfile,
    SellerRequest, Settings, Watch, WatchInput, Workspace, WorkspaceInput, now,
)
from .providers import HTTP_TIMEOUT, MAX_BYTES, MAX_SOURCES, WORKERS, LiveResearch, OpenAIClassifier, ProviderError, validate_inputs
from .public import LimitExceeded, PublicConfig, allowed_hosts
from .sellers import load_sellers
from .store import DEFAULT_WORKSPACE, Actor, MainWorkspace, Store, WorkspaceBusy
from .workflow import HUMAN, BudgetReached, ServiceFull, SiteBusy, Workflow, WorkflowConflict

MAX_WORKSPACES = 50
FREE_FAILURES = 3  # Failed model calls a day that a company, or a workspace without one, is not charged for.
WEBHOOK_TESTS = 30  # A day, counted the same way.
DELIVERIES = 8  # Threads that wait for customers' webhooks and HubSpot, so slow ones cannot take every thread.
WATCHING = {1: "every hour", 24: "every day", 168: "every week"}
MAX_PROFILES = 20  # Written by hand, in one workspace.
ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
load_dotenv(ROOT / ".env")  # Before anything reads the environment, including the allowed-hosts middleware below.


class Metrics(TypedDict):
    accounts_discovered: int
    accounts_researched: int
    high_priority_accounts: int
    buying_signals_detected: int
    outreach_drafts_generated: int
    drafts_awaiting_review: int


def load_workflow(max_concurrent: int = 1, keep_queued: bool = False) -> Workflow:
    load_dotenv(ROOT / ".env")
    database = Path(os.environ.get("SIGNALOPS_DB") or ROOT / "data" / "signalops.sqlite3")
    seller_dir = os.getenv("SIGNALOPS_SELLER_DIR")
    key = os.getenv("OPENAI_API_KEY")
    model_name = os.getenv("OPENAI_MODEL") or ("gpt-4o-mini" if key else None)
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    model = OpenAIClassifier(base, key, model_name) if key and model_name else None
    store = Store(database)
    store.initialize(keep_queued)
    sellers = load_sellers(Path(seller_dir) if seller_dir else None)
    return Workflow(store, sellers, LiveResearch(os.getenv("TAVILY_API_KEY"), model, sellers), model, max_concurrent)


def seed_demo(workflow: Workflow, replace: bool = False) -> ResetResult:
    sample = Campaign(
        id=str(uuid4()), created_at=now(), is_sample=True,
        name="API & AI infrastructure signals", mode="demo", account_limit=6,
        objective="Find evidence-backed reasons to start an infrastructure discovery conversation.",
        technology_interests="AI infrastructure, APIs, Kubernetes",
    )
    run = Run(id=str(uuid4()), campaign_id=sample.id, status="queued", started_at=now())
    with workflow.store.connect(write=True) as connection:
        if workflow.store.sample_is_running(connection):
            raise WorkflowConflict("Wait for the active sample run before preparing the sample.")
        if workflow.store.active_run_count(connection) >= workflow.max_concurrent:
            raise WorkflowConflict("Wait for the active campaign before preparing the sample.")
        if replace:
            workflow.store.delete_sample(connection)
        workflow.store.insert_campaign(connection, sample)
        workflow.store.write_run(connection, run)
    workflow.execute(run.id)
    return ResetResult(campaign_id=sample.id, run_id=run.id)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv(ROOT / ".env")
    config = PublicConfig.from_env()
    people = AccountsConfig.from_env()
    costs.check_settings()
    workflow = load_workflow(config.max_concurrent, keep_queued=people.companies)
    workflow.budget = costs.monthly_budget()
    app.state.public = config
    app.state.workflow = workflow
    app.state.accounts = Accounts(workflow.store, people)
    workflow.queueing = people.companies
    if people.companies:
        workflow.max_concurrent = public._number("SIGNALOPS_MAX_CONCURRENT_RUNS", 3)
        workflow.daily_limit = people.service_daily
    # Visitors must not be able to post into the operator's Slack or CRM, so public mode has no integrations.
    # Hunter's terms need its written consent for a service like this one, so companies get it only once the operator says so.
    integrations = Integrations(workflow.store, config.enabled, hunter=not people.companies or public._flag("SIGNALOPS_HUNTER"))
    app.state.integrations = integrations
    app.state.deliveries = CapacityLimiter(DELIVERIES)
    app.state.webhook = integrations.env_webhook  # The environment's defaults, used by the default workspace.
    app.state.crm = integrations.env_hubspot
    if not config.enabled:
        workflow.live.directory = integrations.hunter
        workflow.on_alerts = lambda campaign, alerts: deliver_alerts(
            integrations.webhook(campaign.workspace_id), workflow, campaign, alerts)
    if not people.companies and not any(item.is_sample for item in workflow.store.campaigns()):
        seed_demo(workflow)
    readiness = app.state.readiness = Readiness(workflow.store)
    if problem := operator_alerts.webhook_problem():  # Not worth refusing to start for.
        logging.getLogger("signalops.alerts").error(problem)
    tasks = [asyncio.create_task(watch_loop(workflow, app.state.accounts, readiness.beat))]
    if config.enabled:
        tasks.append(asyncio.create_task(clean_daily(workflow)))
    if people.companies:  # Runs that were waiting when the server stopped. They were charged when they were queued.
        tasks += [asyncio.create_task(asyncio.to_thread(workflow.drain)) for _ in range(workflow.max_concurrent)]
    yield
    workflow.stopping = True
    for task in tasks:
        task.cancel()
    readiness.close()


def deliver_alerts(hook: notify.Webhook | None, workflow: Workflow, campaign: Campaign, alerts: list[Alert]) -> None:
    if hook is None:  # This campaign's workspace has no webhook.
        return
    accounts = {item: account for item in {alert.account_id for alert in alerts}
                if (account := workflow.store.account(item)) is not None}
    hook.send(notify.alerts_event(campaign.name, alerts, accounts, workflow.store.workspace(campaign.workspace_id)))


def upkeep(accounts: Accounts) -> None:
    """What demo visitors left, expired links and registrations, data retention, companies that leave, then email updates."""
    if not accounts.config.public:  # The public demo cleans up by itself, and restores its sample.
        try:
            accounts.store.delete_left_visitors(*public.visitor_cutoffs())
        except Exception as exc:  # Tried again on the next tick.
            logging.getLogger("signalops.public").error("Cleanup failed (%s).", type(exc).__name__)
    try:
        accounts.forget_expired()
    except Exception as exc:  # Tried again on the next tick.
        logging.getLogger("signalops.accounts").error("Cleanup failed (%s).", type(exc).__name__)
    retention.tick(accounts.store)
    closing.tick(accounts)
    updates.tick(accounts)


def service_upkeep(workflow: Workflow, accounts: Accounts) -> None:
    """What every server needs, with accounts on or off. Nothing here may raise."""
    try:
        measure.flush(workflow.store)
    except Exception as exc:  # Kept for the next tick. A full disk must not stop the alert about it.
        logging.getLogger("signalops.measure").error("The measurements could not be saved (%s).", type(exc).__name__)
    operator_alerts.tick(workflow.store, accounts.config, workflow.daily_limit, budget=workflow.budget)
    offsite.tick(workflow.store)  # Last: an upload can take minutes.


def _chore(work: Callable[..., None], *values: Any) -> None:
    try:
        work(*values)
    except Exception as exc:  # Tried again on the next tick. Nobody reads the thread's result, so say it here.
        logging.getLogger("signalops.monitor").error("Upkeep failed (%s).", type(exc).__name__)


async def watch_loop(workflow: Workflow, accounts: Accounts, beat: Callable[[], None] = lambda: None) -> None:
    """Run watched campaigns when they are due. Runs execute in worker threads, like runs a person starts. Upkeep has
    two threads that runs never use: one for the service and, with accounts on, one for accounts. Each does one round at
    a time, so a slow webhook or mail server holds up nothing else. `beat` says that the loop still runs."""
    chores = ThreadPoolExecutor(2, thread_name_prefix="upkeep")
    try:
        await _watch(workflow, accounts, beat, chores)
    finally:
        chores.shutdown(wait=False, cancel_futures=True)


async def _watch(workflow: Workflow, accounts: Accounts, beat: Callable[[], None], chores: ThreadPoolExecutor) -> None:
    service: Future | None = None
    people: Future | None = None
    running: set[asyncio.Task] = set()  # Holds references so finished runs are not garbage-collected early.
    while True:
        await asyncio.sleep(monitor.tick_seconds())
        beat()
        try:
            await asyncio.to_thread(workflow.store.forget_allowances)
            for run_id in await asyncio.to_thread(monitor.tick, workflow):
                task = asyncio.create_task(asyncio.to_thread(workflow.execute, run_id))
                running.add(task)
                task.add_done_callback(running.discard)
        except Exception as exc:  # A failed tick is retried on the next one; it must not stop the server.
            logging.getLogger("signalops.monitor").error("Monitoring tick failed (%s).", type(exc).__name__)
        if service is None or service.done():
            service = chores.submit(_chore, service_upkeep, workflow, accounts)
        if accounts.config.enabled and (people is None or people.done()):
            people = chores.submit(_chore, upkeep, accounts)


async def clean_daily(workflow: Workflow) -> None:
    """Public mode keeps visitor data for a day: clean at startup and then hourly."""
    while True:
        try:
            await asyncio.to_thread(public.cleanup, workflow, lambda: seed_demo(workflow))
        except Exception as exc:  # A failed pass is retried in an hour; it must not stop the server.
            logging.getLogger("signalops.public").error("Cleanup failed (%s).", type(exc).__name__)
        await asyncio.sleep(3600)


app = FastAPI(title="SignalOps AI", description="Local account research and human-reviewed outreach preparation.", lifespan=lifespan,
              dependencies=[Depends(gate)])
app.include_router(account_routes.router)
app.include_router(company_routes.router)
app.include_router(operator_routes.router)
app.include_router(agent_routes.router)
app.include_router(update_routes.router)
app.include_router(sso_routes.router)
app.include_router(contact_routes.router)
app.include_router(style_routes.router)
app.include_router(outcome_routes.router)


class HostCheck(TrustedHostMiddleware):
    """Reject unknown Host headers, except on the health checks: Fly probes them by the machine's private IP."""

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] == "http" and scope["path"] in ("/api/health", "/api/ready"):
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


app.add_middleware(HostCheck, allowed_hosts=allowed_hosts())


@app.middleware("http")
async def browser_boundary(request: Request, call_next):
    if request.method in ("POST", "PATCH", "PUT", "DELETE"):
        expected = request.headers.get("host", "").casefold()
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site")
        if site == "cross-site" or (origin and urlsplit(origin).netloc.casefold() != expected):
            return JSONResponse({"detail": "Use this application from its own address to change data."}, status_code=403)
    path, started = request.url.path, time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        measure.count("error")
        raise
    if response.status_code >= 500 and path != "/api/ready":  # That one answers 503 to say what the watcher asked.
        measure.count("error")
    if request.method == "GET" and not path.startswith("/static/") and path not in ("/api/health", "/api/ready"):
        busy = request.app.state.workflow.busy
        measure.observe("page_busy" if busy else "page", (time.perf_counter() - started) * 1000)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path not in ("/docs", "/redoc", "/docs/oauth2-redirect"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ProviderError)
async def provider_error(request: Request, exc: ProviderError):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(WorkflowConflict)
async def workflow_error(request: Request, exc: WorkflowConflict):
    if isinstance(exc, SiteBusy) and config_of(request).enabled:
        return JSONResponse({"detail": "The demo is busy, try again in a minute." if actor_of(request) is None else "SignalOps is busy. Try again in a minute."}, status_code=429)
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    """FastAPI's default echoes each rejected value back, which can be a token. Keep where and why, not what."""
    issues = [{key: value for key, value in item.items() if key in ("loc", "msg", "type")} for item in exc.errors()]
    return JSONResponse({"detail": issues}, status_code=422)


@app.exception_handler(BudgetReached)
@app.exception_handler(ServiceFull)
@app.exception_handler(LimitExceeded)
async def limit_error(request: Request, exc: LimitExceeded | BudgetReached | ServiceFull):
    return JSONResponse({"detail": str(exc)}, status_code=429)


# ---- Workspaces --------------------------------------------------------------------------------

@app.get("/api/workspaces")
def workspaces(request: Request, workflow: Workflow = Depends(current)) -> list[Workspace]:
    who = identity(request)
    if who is not None:
        found = {item.id: item for item in workflow.store.workspaces()}
        return [found[key].model_copy(update={"role": role}) for key, role in who.roles.items() if key in found]
    if config_of(request).enabled:
        scope = scope_of(request)
        count = len(workflow.store.campaigns(scope.workspace_id))
        return [Workspace(id=scope.workspace_id, name="Your demo workspace", created_at=now(), campaigns=count,
                          deletable=False, role=scope.role)]
    return workflow.store.workspaces()


@app.post("/api/workspaces", status_code=201)
def create_workspace(payload: WorkspaceInput, request: Request, workflow: Workflow = Depends(current)) -> Workspace:
    if not may_create_workspace(request):
        raise HTTPException(403, "The public demo gives each visitor one workspace. Sign in or self-host SignalOps for client workspaces.")
    who = identity(request)
    company = workflow.store.workspace_company(scope_of(request).workspace_id) if who and who.roles else None  # The one they work in now.
    if company and not workflow.store.owns_company(scope_of(request).workspace_id, person(request).id):
        raise HTTPException(403, "Only an owner of your company's main workspace can create another one.")
    created = workflow.store.create_workspace(payload.name, MAX_WORKSPACES, person(request).id if who else None, company)
    if created is None:
        raise HTTPException(409, f"SignalOps keeps up to {MAX_WORKSPACES} workspaces. Delete one you no longer need.")
    record(request, "workspace.created", created.id, created.name, created.id)
    return (workflow.store.workspace(created.id) or created).model_copy(update={"role": created.role})


@app.patch("/api/workspaces/{workspace_id}")
def rename_workspace(workspace_id: str, payload: WorkspaceInput, request: Request,
                     workflow: Workflow = Depends(current)) -> Workspace:
    require_role(request, workspace_id, "owner")
    if not workflow.store.rename_workspace(workspace_id, payload.name):
        raise HTTPException(404, "Workspace was not found.")
    record(request, "workspace.renamed", workspace_id, payload.name, workspace_id)
    found = workflow.store.workspace(workspace_id)
    assert found is not None
    return found


@app.put("/api/workspaces/{workspace_id}/budget")
def set_budget(workspace_id: str, payload: BudgetInput, request: Request, workflow: Workflow = Depends(current)) -> Workspace:
    """The most live runs this workspace may use in a calendar month. None for no limit, 0 to pause."""
    require_role(request, workspace_id, "owner")
    workflow.store.set_live_limit(workspace_id, payload.live_limit)
    limit = payload.live_limit
    record(request, "workspace.budget_changed", workspace_id, "No limit" if limit is None else f"{limit} live run{'' if limit == 1 else 's'} a month", workspace_id)
    found = workflow.store.workspace(workspace_id)
    assert found is not None
    return found


def integrations_of(request: Request) -> Integrations:
    return request.app.state.integrations


def integrations_allowed(request: Request, workspace_id: str, change: bool = False) -> None:
    require_role(request, workspace_id, "owner" if change else None)
    if config_of(request).enabled:
        raise HTTPException(403, "Integrations are off on this server. Self-host SignalOps to connect a webhook or HubSpot.")


@app.get("/api/workspaces/{workspace_id}/integrations")
def workspace_integrations(workspace_id: str, request: Request) -> dict:
    """Which integrations a workspace uses. Never a token or a secret."""
    integrations_allowed(request, workspace_id)
    return integrations_of(request).status(workspace_id)


@app.put("/api/workspaces/{workspace_id}/integrations")
def save_workspace_integrations(workspace_id: str, payload: IntegrationsInput, request: Request) -> dict:
    integrations_allowed(request, workspace_id, change=True)
    try:
        integrations_of(request).save(workspace_id, payload.model_dump())
    except VaultMissing as exc:
        raise HTTPException(503, "Set SIGNALOPS_SECRET_KEY and restart to store tokens for a workspace. Create one "
                                 'with: python -c "from cryptography.fernet import Fernet; '
                                 'print(Fernet.generate_key().decode())"') from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    names = {"webhook_url": "webhook URL", "webhook_secret": "signing secret", "hubspot_token": "HubSpot token", "hunter_key": "Hunter key"}
    changed = [("removed " if value == "" else "saved ") + names[key] for key, value in payload.model_dump(exclude_none=True).items()]
    if changed:
        record(request, "integrations.changed", workspace_id, ", ".join(changed).capitalize().replace("hubspot", "HubSpot").replace("hunter", "Hunter").replace("url", "URL"), workspace_id)
    return integrations_of(request).status(workspace_id)


@app.delete("/api/workspaces/{workspace_id}", status_code=204)
def delete_workspace(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    require_role(request, workspace_id, "owner")
    if workspace_id == DEFAULT_WORKSPACE:
        raise HTTPException(409, "The default workspace can be renamed but not deleted.")
    try:
        deleted = workflow.store.delete_workspace(workspace_id)
    except MainWorkspace as exc:
        raise HTTPException(409, "This is your company's main workspace, so it stays. To delete everything, open Settings and choose Close company.") from exc
    except WorkspaceBusy as exc:
        raise HTTPException(409, "A campaign in this workspace is running. Delete it when the run finishes.") from exc
    if not deleted:
        raise HTTPException(404, "Workspace was not found.")
    return Response(status_code=204)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "product": "SignalOps AI"}


@app.get("/api/ready")
async def ready(request: Request) -> JSONResponse:
    """For watchers. Open to anyone, so it says which part fails and never why."""
    found = await request.app.state.readiness.check()
    return JSONResponse(found, status_code=200 if found["status"] == "ok" else 503)


@app.get("/api/public")
def public_status(request: Request, workflow: Workflow = Depends(current)) -> dict[str, bool | int | None]:
    """`enabled` means this caller is an anonymous demo visitor. Signed-in people only see the runs they have left."""
    config, who = config_of(request), identity(request)
    if not config.enabled or (who is not None and not who.roles):
        return {"enabled": False, "live_runs_left": None}
    share = allowance(request)
    assert share
    with workflow.store.connect() as connection:
        left = public.remaining(connection, config, *share)
    return {"enabled": who is None, "live_runs_left": left}


@app.get("/api/settings")
def settings(request: Request, workflow: Workflow = Depends(current)) -> Settings:
    status = integrations_of(request).status(scope_of(request).workspace_id)
    return Settings(
        webhook=status["webhook"], crm=status["hubspot"], hunter=status["hunter"], integrations_can_store=status["can_store"],
        integrations_need_reentry=status["needs_reentry"],
        mode="demo", search_configured=bool(workflow.live.tavily_key),
        model_configured=bool(workflow.model), model=workflow.model.model if workflow.model else None,
        limits={
            "max_accounts": 12, "max_sources_per_account": MAX_SOURCES, "concurrent_accounts": WORKERS,
            "request_timeout_seconds": HTTP_TIMEOUT, "max_response_bytes": MAX_BYTES, "max_provider_attempts": 2,
        },
        products=[] if is_customer(request, workflow) else workflow.sellers["kong"].products,
        sellers=visible_sellers(request, workflow),
        signal_types=signal_types(),
    )


def is_customer(request: Request, workflow: Workflow) -> bool:
    """The current workspace belongs to a company that registered: no built-in profiles, and no sample data."""
    return workflow.store.workspace_company(scope_of(request).workspace_id) is not None


def visible_sellers(request: Request, workflow: Workflow) -> list[SellerProfile]:
    """The current workspace's own profiles, after the built-in ones unless it is a customer's."""
    built_in = [] if is_customer(request, workflow) else workflow.sellers.values()
    return [*built_in, *workflow.store.seller_profiles(scope_of(request).workspace_id)]


@app.post("/api/sellers", status_code=201)
def write_seller(payload: ProductInput, request: Request, workflow: Workflow = Depends(current)) -> SellerProfile:
    """A profile from a person's own answers. It needs no model and costs nothing."""
    scope = scope_of(request)
    if len(workflow.store.seller_profiles(scope.workspace_id)) >= MAX_PROFILES:
        raise HTTPException(409, f"A workspace keeps up to {MAX_PROFILES} profiles. Delete one you no longer need.")
    try:
        profile = profiles.written_profile(payload)
    except profiles.EditRejected as exc:
        raise HTTPException(422, str(exc)) from exc
    workflow.store.save_seller_profile(profile, scope.visitor, scope.workspace_id)
    record(request, "profile.created", profile.id, profile.name)
    return profile


def account_key(workflow: Workflow, workspace_id: str) -> str:
    """What daily counts belong to. A company can make new workspaces all day."""
    return workflow.store.workspace_company(workspace_id) or workspace_id


@app.post("/api/sellers/generate", status_code=201)
def generate_seller(payload: SellerRequest, request: Request, workflow: Workflow = Depends(current)) -> SellerProfile:
    if workflow.model is None:
        raise HTTPException(503, "Building a profile from a website needs a model. Set OPENAI_API_KEY and restart.")
    scope = scope_of(request)
    with paid_action(request, workflow) as charge:
        providers.start_meter()
        try:
            profile = profiles.generate_profile(payload.website, workflow.model)
        except profiles.NoProducts:
            charge.keep = True  # The model answered, so the run was used.
            raise
        except profiles.ModelUnavailable as exc:
            charge.keep = not workflow.store.count_once_more("model-failed:" + account_key(workflow, scope.workspace_id), FREE_FAILURES)
            raise HTTPException(502, f"The model could not draft a profile ({exc}). Try again in a minute.") from exc
        finally:
            with workflow.store.connect(write=True) as connection:
                workflow.add_spending(connection, scope.workspace_id)
        workflow.store.save_seller_profile(profile, scope.visitor, scope.workspace_id)
    record(request, "profile.created", profile.id, profile.name)
    return profile


def own_generated_profile(request: Request, workflow: Workflow, profile_id: str) -> SellerProfile:
    """A generated profile this caller may change. Built-in and other visitors' profiles look absent."""
    found = workflow.store.seller_profile(profile_id)
    if found is None or found[1] != scope_of(request).workspace_id:
        raise HTTPException(404, "No editable profile has that id. Built-in profiles cannot be changed.")
    return found[0]


@app.put("/api/sellers/{profile_id}")
def edit_seller(profile_id: str, payload: SellerEdit, request: Request, workflow: Workflow = Depends(current)) -> SellerProfile:
    profile = own_generated_profile(request, workflow, profile_id)
    if workflow.store.profile_usage(profile_id)[1]:
        raise HTTPException(409, "A campaign that uses this profile is running. Edit it when the run finishes.")
    try:
        updated = profiles.apply_edit(profile, payload)
    except profiles.EditRejected as exc:
        raise HTTPException(422, str(exc)) from exc
    workflow.store.update_seller_profile(updated)
    record(request, "profile.changed", profile_id, updated.name)
    return updated


@app.delete("/api/sellers/{profile_id}", status_code=204)
def delete_seller(profile_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    profile = own_generated_profile(request, workflow, profile_id)
    used = workflow.store.profile_usage(profile_id)[0]
    if used:
        raise HTTPException(409, f"{used} campaign(s) use this profile. It can be deleted when they are gone.")
    workflow.store.delete_seller_profile(profile_id)
    record(request, "profile.deleted", profile_id, profile.name)
    return Response(status_code=204)


def signal_types() -> list[dict[str, str]]:
    return [{"key": key, "label": rule.label, "kind": rule.kind} for key, rule in agents.RULES.items()]


@app.get("/api/campaigns")
def campaigns(request: Request, workflow: Workflow = Depends(current)) -> list[Campaign]:
    scope = scope_of(request)
    return workflow.store.campaigns(scope.workspace_id, include_sample=scope.public)


@app.post("/api/campaigns", status_code=201)
def create_campaign(payload: CampaignInput, request: Request, workflow: Workflow = Depends(current)) -> Campaign:
    validate_inputs(payload.companies, payload.urls)
    if payload.seller_profile not in {item.id for item in visible_sellers(request, workflow)}:
        raise HTTPException(422, "Unknown seller profile.")
    if payload.mode == "demo" and is_customer(request, workflow):
        raise HTTPException(422, "Sample data is not available here. Choose live research.")
    agent_routes.check_agents(request, workflow, payload.agents)
    if payload.mode == "live":
        workflow.live.require_discovery_input(payload, scope_of(request).workspace_id)
    config = config_of(request)
    scope = scope_of(request)
    share = allowance(request)
    if share:
        with workflow.store.connect(write=True) as connection:
            public.reserve_campaign(connection, config, share[0])
    created = workflow.store.create_campaign(payload, owner=scope.visitor, workspace_id=scope.workspace_id)
    record(request, "campaign.created", created.id, created.name)
    return created


@app.get("/api/campaigns/{campaign_id}")
def get_campaign(campaign_id: str, request: Request, workflow: Workflow = Depends(current)) -> Campaign:
    """A campaign this request may see and change. Other workspaces' campaigns look absent."""
    campaign = workflow.store.campaign(campaign_id)
    if campaign is None or not scope_of(request).sees(campaign):
        raise HTTPException(404, "Campaign was not found.")
    return campaign


@app.post("/api/campaigns/{campaign_id}/import")
def import_accounts(
    campaign_id: str, payload: ImportInput, request: Request, workflow: Workflow = Depends(current),
) -> list[AccountSummary]:
    validate_inputs(payload.companies, payload.urls)
    target = get_campaign(campaign_id, request, workflow)
    if target.is_sample and config_of(request).enabled:
        raise HTTPException(403, "The sample is shared by every visitor. Create your own campaign to add companies.")
    if not payload.companies and not payload.urls:
        raise HTTPException(422, "Provide at least one company or URL.")

    def merged(connection: sqlite3.Connection) -> Campaign:
        campaign = workflow.store.read_campaign(connection, campaign_id)
        if campaign is None:
            raise HTTPException(404, "Campaign was not found.")
        if workflow.active(connection, campaign_id):
            raise WorkflowConflict("Wait for this campaign run to finish before importing accounts.")
        companies = list(dict.fromkeys([*campaign.companies, *payload.companies]))
        urls = list(dict.fromkeys([*campaign.urls, *payload.urls]))
        if len(companies) > 20 or len(urls) > 20:
            raise HTTPException(422, "A campaign supports up to 20 company entries and 20 source URLs.")
        campaign.companies = companies
        campaign.urls = urls
        return campaign

    with paid_action(request, workflow, target.mode == "live") as charge:
        with workflow.store.connect() as connection:
            campaign = merged(connection)
        # Searching can take a while, and nobody else can save anything during a write transaction, so it comes first.
        candidates = workflow.unique_candidates(campaign, workflow.provider(campaign).discover(campaign))
        charge.keep = True  # The searches are spent, even if another import filled the campaign meanwhile.
        with workflow.store.connect(write=True) as connection:
            campaign = merged(connection)
            workflow.persist_candidates(connection, campaign, candidates)
            workflow.store.write_campaign(connection, campaign)
    record(request, "campaign.sources_added", campaign_id, campaign.name)
    return workflow.store.accounts(campaign_id, within=visible_ids(request, workflow))


@app.post("/api/campaigns/{campaign_id}/run", status_code=202)
def run_campaign(
    campaign_id: str, background_tasks: BackgroundTasks, request: Request, workflow: Workflow = Depends(current),
) -> Run:
    campaign = get_campaign(campaign_id, request, workflow)
    with paid_action(request, workflow, campaign.mode == "live", queued=True):
        try:
            run = workflow.enqueue(campaign_id)
        except KeyError as exc:
            raise HTTPException(404, "Campaign was not found.") from exc
    who = identity(request)
    if who and who.user:
        updates.note_run(workflow.store, who.user.id, campaign.workspace_id, run.id)
    record(request, "campaign.run", campaign_id, campaign.name)
    background_tasks.add_task(workflow.execute, run.id)
    return run


@app.get("/api/watches")
def watches(request: Request, workflow: Workflow = Depends(current)) -> list[Watch]:
    visible = visible_ids(request, workflow)
    return [item for item in workflow.store.watches() if item.campaign_id in visible]


@app.put("/api/campaigns/{campaign_id}/watch")
def watch_campaign(campaign_id: str, payload: WatchInput, request: Request, workflow: Workflow = Depends(current)) -> Watch:
    campaign = get_campaign(campaign_id, request, workflow)
    if config_of(request).enabled and (campaign.is_sample or campaign.mode == "live"):
        raise HTTPException(
            403, "This server can watch your own offline demo campaigns. Self-host SignalOps to watch live research."
        )
    if payload.interval_hours == 1 and campaign.mode != "demo":
        raise HTTPException(422, "Hourly checks are for offline demo campaigns. Watch live research daily or weekly.")
    if scope_of(request).public and payload.interval_hours != 1:
        raise HTTPException(422, "Public demo campaigns last a day, so they are checked hourly.")
    watch = monitor.new_watch(campaign_id, payload.interval_hours)
    existing = workflow.store.watch(campaign_id)
    if existing:
        watch = watch.model_copy(update={
            "created_at": existing.created_at, "last_checked_at": existing.last_checked_at,
            "last_run_id": existing.last_run_id,
        })
    workflow.store.save_watch(watch)
    record(request, "campaign.watched", campaign_id, f"{campaign.name}, {WATCHING[payload.interval_hours]}")
    return watch


@app.delete("/api/campaigns/{campaign_id}/watch", status_code=204)
def unwatch_campaign(campaign_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    campaign = get_campaign(campaign_id, request, workflow)
    if workflow.store.delete_watch(campaign_id):
        record(request, "campaign.unwatched", campaign_id, campaign.name)
    return Response(status_code=204)


@app.get("/api/alerts")
def alerts(request: Request, campaign_id: str | None = None, unread: bool = False,
           workflow: Workflow = Depends(current)) -> list[Alert]:
    visible = visible_ids(request, workflow)
    if campaign_id and campaign_id not in visible:
        return []
    return [item for item in workflow.store.alerts(campaign_id, unread, within=visible)]


@app.post("/api/alerts/read")
def read_alerts(payload: AlertsRead, request: Request, workflow: Workflow = Depends(current)) -> dict[str, int]:
    scope = scope_of(request)
    if payload.campaign_id:
        get_campaign(payload.campaign_id, request, workflow)
        return {"updated": workflow.store.mark_alerts_read([payload.campaign_id])}
    # Everything in the caller's workspace. The shared sample's alerts stay unread for other visitors.
    owned = workflow.store.campaign_ids(scope.workspace_id)
    return {"updated": workflow.store.mark_alerts_read(sorted(owned))}


@app.get("/api/runs")
def runs(request: Request, campaign_id: str | None = None, workflow: Workflow = Depends(current)) -> list[Run]:
    return workflow.store.runs(campaign_id, within=visible_ids(request, workflow))


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, request: Request, workflow: Workflow = Depends(current)) -> Run:
    run = workflow.store.run(run_id)
    if run is None or run.campaign_id not in visible_ids(request, workflow):
        raise HTTPException(404, "Run was not found.")
    return run


@app.post("/api/runs/{run_id}/retry", status_code=202)
def retry_run(
    run_id: str, background_tasks: BackgroundTasks, request: Request, workflow: Workflow = Depends(current),
) -> Run:
    prior = get_run(run_id, request, workflow)
    campaign = get_campaign(prior.campaign_id, request, workflow)
    with paid_action(request, workflow, campaign.mode == "live", queued=True):
        run = workflow.enqueue(prior.campaign_id, retry_id=run_id)
    record(request, "campaign.retried", campaign.id, campaign.name)
    background_tasks.add_task(workflow.execute, run.id)
    return run


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: str, request: Request, workflow: Workflow = Depends(current)) -> Run:
    campaign = get_campaign(get_run(run_id, request, workflow).campaign_id, request, workflow)
    try:
        cancelled = workflow.cancel(run_id)
    except KeyError as exc:
        raise HTTPException(404, "Run was not found.") from exc
    record(request, "campaign.cancelled", campaign.id, campaign.name)
    return cancelled


@app.get("/api/accounts")
def accounts(request: Request, campaign_id: str | None = None, workflow: Workflow = Depends(current)) -> list[AccountSummary]:
    return workflow.store.accounts(campaign_id, within=visible_ids(request, workflow))


@app.get("/api/accounts/{account_id}")
def get_account(account_id: str, request: Request, workflow: Workflow = Depends(current)) -> Account:
    return require_visible_account(request, workflow, account_id)


@app.get("/api/metrics")
def metrics(request: Request, campaign_id: str | None = None, workflow: Workflow = Depends(current)) -> Metrics:
    summaries = workflow.store.accounts(campaign_id, within=visible_ids(request, workflow))
    records = [record for item in summaries if (record := workflow.store.account(item.id)) is not None]
    return {
        "accounts_discovered": len(records),
        "accounts_researched": sum(item.research_status == "researched" for item in records),
        "high_priority_accounts": sum(item.priority == "high" for item in records),
        "buying_signals_detected": sum(len(item.signals) for item in records),
        "outreach_drafts_generated": sum(len(item.drafts) for item in records),
        "drafts_awaiting_review": sum(draft.status == "pending" for item in records for draft in item.drafts),
    }


@app.get("/api/review")
def review_queue(request: Request, workflow: Workflow = Depends(current)) -> list[ReviewAccount]:
    """Drafts waiting for a person, best account first."""
    queue = []
    visible = visible_ids(request, workflow)
    if scope_of(request).public:  # A visitor with a copy of the sample reviews that one, not the same companies twice.
        seen = [item for item in workflow.store.campaigns() if item.id in visible]
        if any(item.mode == "demo" and not item.is_sample for item in seen):
            visible = visible - {item.id for item in seen if item.is_sample}
    for item in workflow.store.accounts(within=visible):
        account = workflow.store.account(item.id)
        if account is None:  # Deleted since the list was read.
            continue
        waiting = [draft for draft in account.drafts if draft.status == "pending"]
        if waiting:
            queue.append(ReviewAccount(
                **account.model_dump(include=set(ReviewAccount.model_fields) - {"drafts"}), drafts=waiting))
    return queue


@app.get("/api/campaigns/{campaign_id}/report", response_class=HTMLResponse)
def campaign_report(campaign_id: str, request: Request, workflow: Workflow = Depends(current)) -> HTMLResponse:
    scope = scope_of(request)
    campaign = workflow.store.campaign(campaign_id)
    if campaign is None or not scope.sees(campaign):
        raise HTTPException(404, "Campaign was not found.")
    found = [account for item in workflow.store.accounts(campaign_id) if (account := workflow.store.account(item.id))]
    workspace = None if scope.public else workflow.store.workspace(scope.workspace_id)
    seller = next((item.name for item in visible_sellers(request, workflow) if item.id == campaign.seller_profile), "Unknown seller")
    return HTMLResponse(report.render(campaign, found, workspace.name if workspace and workspace.name != "My workspace" else "", seller, now()))


def revise_draft(draft_id: str, workflow: Workflow, operation: Literal["edit", "regenerate", "approve", "unapprove"], body: str | None = None,
                 accept_unsourced: bool = False, actor: Actor | None = None) -> Draft:
    """Change one draft, with its audit event, in one transaction."""
    with workflow.store.connect(write=True) as connection:
        return revise_draft_in(connection, draft_id, workflow, operation, body, accept_unsourced, actor)


def revise_draft_in(connection: sqlite3.Connection, draft_id: str, workflow: Workflow,
                    operation: Literal["edit", "regenerate", "approve", "unapprove"], body: str | None = None,
                    accept_unsourced: bool = False, actor: Actor | None = None) -> Draft:
    store = workflow.store
    draft = store.read_draft(connection, draft_id)
    account = store.read_account(connection, draft.account_id) if draft else None
    if not draft or not account:
        raise HTTPException(404, "Draft was not found.")
    if workflow.active(connection, account.campaign_id):
        raise WorkflowConflict("Wait for this campaign run to finish before changing a draft.")
    if operation == "edit" and body is not None and draft.body != body:
        draft.body = body
    elif operation == "regenerate":
        updated = next(item for item in agents.generate_drafts(account) if item.channel == draft.channel)
        draft.body = draft.generated_body = updated.body
        draft.evidence_ids = updated.evidence_ids
    elif operation == "edit" or (operation == "unapprove" and draft.status != "approved"):
        return draft
    campaign = store.read_campaign(connection, account.campaign_id)
    repeated = operation == "approve" and draft.status == "approved"  # Approving again asks nothing new of the text.
    crew.recheck(draft, account, store.read_writing_rules(connection, campaign.workspace_id) if campaign and not repeated else None)
    if operation == "approve":
        if account.research_status != "researched" or draft.review.status != "pass":
            raise HTTPException(409, "Resolve verification issues and complete research before approval. " + " ".join(draft.review.issues))
        if draft.status == "approved":
            return draft
        if store.open_change_requests(connection, draft.id):
            raise HTTPException(409, "Someone asked for a change to this draft. Resolve their request before you approve it.")
        # The checker can miss a real source, so an unsourced line is a warning. A person must accept it knowingly.
        unsourced = [line.text for line in draft.review.lines if line.kind == "unsupported"]
        if unsourced and not accept_unsourced:
            raise HTTPException(409, "These lines have no source: " + " ".join(unsourced) + " Edit them, or accept them to approve.")
        draft.status = "approved"
        draft.approved_at = now()
        draft.approved_by = None if actor is None or actor[0] == "local" else ("key:" if actor[0] == "key" else "") + actor[1]
        draft.confirmed_lines = unsourced
    else:
        draft.status = "pending"
        draft.approved_at = draft.approved_by = None
        draft.confirmed_lines = []
        if operation != "unapprove":  # Undoing an approval leaves the text, and so the version, as it was.
            draft.version += 1
    draft.updated_at = now()
    store.write_draft(connection, draft)
    if actor and campaign:  # In the same transaction: an approval is never saved without its record.
        confirmed = len(draft.confirmed_lines)
        store.write_event(
            connection, campaign.workspace_id, actor,
            "draft." + {"edit": "edited", "regenerate": "rewritten", "approve": "approved", "unapprove": "unapproved"}[operation], draft.id,
            f"{draft.channel.replace('_', ' ').capitalize()} to {account.name}, version {draft.version}"
            + (f", {confirmed} line{'s' if confirmed > 1 else ''} confirmed without a source" if confirmed else ""))
    latest = store.latest_run_id(connection, account.campaign_id)
    run = store.read_run(connection, latest) if latest else None
    step = next((item for item in run.steps if item.name == HUMAN and item.account_id == account.id), None) if run else None
    if run and step:
        drafts = store.read_drafts(connection, account.id)
        approved = sum(item.status == "approved" for item in drafts)
        step.status = "completed" if approved else "awaiting_review"
        step.summary = f"{approved} approved, {len(drafts) - approved} waiting for review."
        step.outputs = {"approved": approved, "drafts_waiting": len(drafts) - approved}
        store.write_step(connection, run.id, step)
    return draft


@app.patch("/api/drafts/{draft_id}")
def edit_draft(draft_id: str, payload: DraftEdit, request: Request, workflow: Workflow = Depends(current)) -> Draft:
    require_changeable_draft(request, workflow, draft_id)
    return revise_draft(draft_id, workflow, "edit", payload.body, actor=actor_of(request))


@app.post("/api/drafts/{draft_id}/feedback", status_code=201, dependencies=[Depends(accounts_on)])
def give_feedback(draft_id: str, payload: FeedbackInput, request: Request, background_tasks: BackgroundTasks,
                  workflow: Workflow = Depends(current)) -> Feedback:
    """Comment on a draft or ask for a change. Viewers may do this too. A request on an approved draft withdraws the
    approval, so the draft goes back to the review queue instead of out in the next export."""
    author, draft = person(request), require_visible_draft(request, workflow, draft_id)
    workspace_id = scope_of(request).workspace_id
    who: Actor = ("user", author.id, "")
    label = draft_label(workflow, draft)
    with workflow.store.connect(write=True) as connection:
        feedback_id = workflow.store.add_feedback(connection, draft, author.id, payload)
        if feedback_id is None:
            raise HTTPException(409, "This draft has all the feedback it can hold.")
        workflow.store.write_event(connection, workspace_id, who, "draft.change_requested" if payload.change else "draft.commented",
                                   draft.id, label)
        latest = workflow.store.read_draft(connection, draft_id)
        if payload.change and latest and latest.status == "approved":
            revise_draft_in(connection, draft_id, workflow, "unapprove", actor=who)
    if payload.change:
        background_tasks.add_task(accounts_of(request).send_request_notice, workspace_id, author, label)
    return workflow.store.feedback(workspace_id, feedback_id)[0]


@app.post("/api/drafts/{draft_id}/approve")
def approve_draft(
    draft_id: str, request: Request, background_tasks: BackgroundTasks, accept_unsourced: bool = False,
    workflow: Workflow = Depends(current),
) -> Draft:
    prior = require_changeable_draft(request, workflow, draft_id)
    draft = revise_draft(draft_id, workflow, "approve", accept_unsourced=accept_unsourced, actor=actor_of(request))
    workspace_id = scope_of(request).workspace_id
    hook = integrations_of(request).webhook(workspace_id)
    if hook and prior and prior.status != "approved" and draft.status == "approved":
        account = workflow.store.account(draft.account_id)
        if account:
            workspace = workflow.store.workspace(workspace_id)
            background_tasks.add_task(deliver, request.app.state.deliveries, hook.send, notify.draft_event(account, draft, workspace))
    hubspot = integrations_of(request).hubspot(workspace_id)
    if hubspot and prior and prior.status != "approved" and draft.status == "approved":
        account = workflow.store.account(draft.account_id)
        if account and account.mode == "live":
            background_tasks.add_task(deliver, request.app.state.deliveries, background_crm, hubspot, workflow, account, draft,
                                      hubspot is integrations_of(request).env_hubspot)
    return draft


@app.post("/api/drafts/{draft_id}/unapprove")
def unapprove_draft(draft_id: str, request: Request, workflow: Workflow = Depends(current)) -> Draft:
    """Put an approved draft back in the review queue. Anything already sent to a webhook or CRM stays there."""
    require_changeable_draft(request, workflow, draft_id)
    return revise_draft(draft_id, workflow, "unapprove", actor=actor_of(request))


CRM_LOCKS: dict[str, threading.Lock] = {}
CRM_LOCKS_GUARD = threading.Lock()


def send_to_crm(hubspot: crm.HubSpot, workflow: Workflow, account: Account, draft: Draft,
                legacy: bool = True) -> CrmSync:
    """Send one approved draft version once. A repeat returns the earlier record.

    Sends for one account run one at a time, so a background send and a manual one cannot both add a note, and
    later drafts reuse the company the first one found or created, in the same HubSpot account only. Records from
    before tokens were fingerprinted count as the environment token's (`legacy`).
    """
    with CRM_LOCKS_GUARD:
        lock = CRM_LOCKS.setdefault(account.id, threading.Lock())
    with lock:
        existing = workflow.store.crm_sync(draft.id, draft.version)
        if existing:
            return existing
        key = token_fingerprint(hubspot.token)
        earlier = [item for item in workflow.store.crm_syncs(account.id)
                   if item.account_key == key or (legacy and item.account_key is None)]
        sync = hubspot.sync(account, draft, earlier[0].company_id if earlier else None)
        sync = sync.model_copy(update={"account_key": key})
        workflow.store.save_crm_sync(sync)
        return sync


def background_crm(hubspot: crm.HubSpot, workflow: Workflow, account: Account, draft: Draft, legacy: bool = True) -> None:
    try:
        send_to_crm(hubspot, workflow, account, draft, legacy)
    except crm.CrmError:
        pass  # Recorded on the client and shown in Settings; the person can resend from the draft.
    except sqlite3.IntegrityError:
        pass  # The draft's workspace was deleted while the note was being sent; there is nothing left to record.


@app.post("/api/drafts/{draft_id}/crm")
def sync_draft(draft_id: str, request: Request, workflow: Workflow = Depends(current)) -> CrmSync:
    hubspot = integrations_of(request).hubspot(scope_of(request).workspace_id)
    if hubspot is None:
        raise HTTPException(404, "HubSpot is not connected for this workspace. Add a token in Settings.")
    draft = require_visible_draft(request, workflow, draft_id)
    account = workflow.store.account(draft.account_id)
    if account is None:
        raise HTTPException(404, "Draft was not found.")
    try:
        sync = send_to_crm(hubspot, workflow, account, draft, hubspot is integrations_of(request).env_hubspot)
    except crm.CrmError as exc:
        raise HTTPException(409 if account.mode != "live" or draft.status != "approved" else 502, str(exc)) from exc
    record(request, "draft.sent_to_hubspot", draft.id, f"{draft.channel.replace('_', ' ').capitalize()} to {account.name}")
    return sync


@app.get("/api/crm/syncs")
def crm_syncs(account_id: str, request: Request, workflow: Workflow = Depends(current)) -> list[CrmSync]:
    require_visible_account(request, workflow, account_id)
    return workflow.store.crm_syncs(account_id)


async def deliver(limiter: CapacityLimiter, send: Callable[..., Any], *values: Any) -> Any:
    """Call an outside service in one of a few threads. Waiting for a turn holds no thread."""
    return await to_thread.run_sync(partial(send, *values), limiter=limiter)


def webhook_to_test(request: Request, workflow: Workflow = Depends(current)) -> notify.Webhook:
    workspace_id = scope_of(request).workspace_id
    hook = integrations_of(request).webhook(workspace_id)
    if hook is None:
        raise HTTPException(404, "No webhook is configured for this workspace. Add one in Settings.")
    if not workflow.store.count_once_more("webhook-test:" + account_key(workflow, workspace_id), WEBHOOK_TESTS):
        raise HTTPException(429, f"The webhook was tested {WEBHOOK_TESTS} times today. Try again tomorrow.")
    return hook


@app.post("/api/integrations/webhook/test")
async def test_webhook(request: Request, hook: notify.Webhook = Depends(webhook_to_test)) -> dict[str, bool]:
    return {"delivered": await deliver(request.app.state.deliveries, hook.send, {"event": "test", "at": now()})}


@app.post("/api/drafts/{draft_id}/regenerate")
def regenerate_draft(draft_id: str, request: Request, workflow: Workflow = Depends(current)) -> Draft:
    require_changeable_draft(request, workflow, draft_id)
    return revise_draft(draft_id, workflow, "regenerate", actor=actor_of(request))


def export_slug(request: Request, workflow: Workflow) -> str:
    scope = scope_of(request)
    found = None if scope.public else workflow.store.workspace(scope.workspace_id)
    return slug(found.name if found else "demo")


@app.get("/api/export")
def export(
    request: Request, format: Literal["csv", "json", "sequencer"] = "csv", approved_only: bool = True, campaign_id: str | None = None,
    account_id: str | None = None, draft_id: str | None = None, workflow: Workflow = Depends(current),
) -> Response:
    store = workflow.store
    visible = visible_ids(request, workflow)
    with store.snapshot() as connection:
        records = [found for item in store.account_ids(connection, campaign_id, account_id)
                   if (found := store.read_account(connection, item)) is not None and found.campaign_id in visible]
        never = {item.value for item in store.suppressions(connection, scope_of(request).workspace_id)}
        chosen = {item.account_id: item for account in records for item in store.read_contacts(connection, account.id)
                  if item.chosen and not store.is_suppressed(never, item.email)}
    record(request, "export.downloaded", campaign_id or "", f"{format.upper()}, {'approved drafts' if approved_only or format == 'sequencer' else 'all drafts'}")
    if format == "sequencer":
        name = f"signalops-{export_slug(request, workflow)}-sequencer.csv"
        return csv_file(SEQUENCER_FIELDS, [row for account in records if (row := sequencer_row(account, chosen.get(account.id)))],
                        {"Content-Disposition": f'attachment; filename="{name}"'})
    rows: list[dict[str, str | int | None]] = []
    for account in records:
        evidence_map = {item.id: item.url for item in account.evidence}
        for draft in account.drafts:
            if (approved_only and draft.status != "approved") or (draft_id and draft.id != draft_id):
                continue
            rows.append({
                "campaign_id": account.campaign_id,
                "account_id": account.id,
                "account": account.name,
                "domain": account.domain,
                "mode": account.mode,
                "score": account.score,
                "priority": account.priority,
                "channel": draft.channel,
                "status": draft.status,
                "approved_at": draft.approved_at,
                "body": draft.body,
                "evidence_ids": " | ".join(draft.evidence_ids),
                "evidence_urls": " | ".join(evidence_map[item] for item in draft.evidence_ids if item in evidence_map),
            })
    headers = {"Content-Disposition": f'attachment; filename="signalops-{export_slug(request, workflow)}-outreach.{format}"'}
    if format == "json":
        return JSONResponse(rows, headers=headers)
    return csv_file(EXPORT_FIELDS, rows, headers)


@app.post("/api/demo/reset")
def reset_demo(request: Request, workflow: Workflow = Depends(current)) -> ResetResult:
    if config_of(request).enabled:
        raise HTTPException(403, "The public demo resets itself daily.")
    if identity(request) is not None:  # The sample lives in the default workspace.
        require_role(request, DEFAULT_WORKSPACE, "owner")
    return seed_demo(workflow, replace=True)


@app.get("/api/demo/evidence/{evidence_id}", response_class=HTMLResponse)
def fixture_evidence(evidence_id: str, request: Request, workflow: Workflow = Depends(current)) -> HTMLResponse:
    for summary in workflow.store.accounts(within=visible_ids(request, workflow)):
        if summary.mode != "demo":
            continue
        account = workflow.store.account(summary.id)
        if not account:
            continue
        for item in account.evidence:
            if item.simulated and item.id == evidence_id:
                page = (
                    '<!doctype html><html lang="en"><meta charset="utf-8">'
                    f'<title>{escape(item.title)} | SignalOps AI</title><body><main>'
                    '<p>SignalOps AI · Simulated evidence</p>'
                    f'<h1>{escape(item.title)}</h1><p>{escape(account.name)} · {escape(item.source_type)}</p>'
                    f'<p>{escape(item.excerpt)}</p><p>Simulated publication: {escape(item.published_at or "Unknown")}</p>'
                    f'<p>Reserved source URL: {escape(item.url)}</p><p><a href="/">Back to SignalOps AI</a></p>'
                    '</main></body></html>'
                )
                return HTMLResponse(page)
    raise HTTPException(404, "Simulated source was not found.")


def page(name: str, request: Request, **values: str) -> HTMLResponse:
    """A public page. Blocks between <!--x--> and <!--/x--> stay where x holds, and are cut elsewhere. `values` are HTML."""
    people = accounts_config(request)
    holds = {"service": people.companies, "demo": not people.companies, "private": bool(people.support_email), "public": not people.support_email,
             "terms": people.terms is not None}
    text = (WEB / name).read_text(encoding="utf-8")
    for block, kept in holds.items():
        text = re.sub(rf"<!--/?{block}-->", "", text) if kept else re.sub(rf"[ \t]*<!--{block}-->.*?<!--/{block}-->\n?", "", text, flags=re.S)
    for key, value in {"support": escape(people.support_email), **values}.items():
        text = text.replace("{" + key + "}", value)
    return HTMLResponse(text, headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
def home(request: Request) -> HTMLResponse:
    """One page, two offers: registering where companies can, the demo elsewhere. The other one's blocks are cut."""
    return page("home.html", request)


@app.post("/api/try-line")
def try_line(payload: tryline.LineInput) -> tryline.Tried:
    """The front page's example, open to everyone. It reads no workspace, stores nothing and calls no provider."""
    return tryline.check(payload.line)


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(WEB / "favicon.ico", media_type="image/x-icon")


@app.get("/security", include_in_schema=False)
def security_page(request: Request) -> HTMLResponse:
    return page("security.html", request)


@app.get("/privacy", include_in_schema=False)
def privacy_page(request: Request) -> HTMLResponse:
    return page("privacy.html", request)


@app.get("/terms", include_in_schema=False)
def terms_page(request: Request) -> HTMLResponse:
    terms = accounts_config(request).terms
    if terms is None:
        raise HTTPException(404, "This site has no terms for companies.")
    return page("terms.html", request, version=escape(terms.version), terms=terms.body())


@app.get("/signin", include_in_schema=False)
def sign_in() -> FileResponse:
    return FileResponse(WEB / "signin.html", headers={"Cache-Control": "no-cache"})


@app.get("/register", include_in_schema=False)
def register_page() -> FileResponse:
    return FileResponse(WEB / "signin.html", headers={"Cache-Control": "no-cache"})


@app.get("/app", include_in_schema=False)
def index(request: Request) -> HTMLResponse:
    """The app. Where the demo is, a shared link shows a card for the tour. A server for companies shows none."""
    return page("index.html", request)


app.mount("/static", StaticFiles(directory=WEB, check_dir=False), name="static")
