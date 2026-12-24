"""HTTP entry point for the SignalOps AI local application."""

import asyncio
import csv
import logging
import io
import os
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from typing_extensions import TypedDict

from . import agents, crew, crm, monitor, notify, profiles, public, report
from .integrations import Integrations, VaultMissing, token_fingerprint
from .models import (
    Account, AccountSummary, Alert, AlertsRead, Campaign, CampaignInput, Channel, CrmSync, Draft, DraftEdit, ImportInput,
    IntegrationsInput, ResetResult, ReviewAccount,
    Run,
    SellerEdit, SellerProfile, SellerRequest, Settings, Watch, WatchInput, Workspace, WorkspaceInput, now,
)
from .providers import HTTP_TIMEOUT, MAX_BYTES, MAX_SOURCES, WORKERS, LiveResearch, OpenAIClassifier, ProviderError, validate_inputs
from .public import LimitExceeded, PublicConfig, allowed_hosts, visitor_hash
from .sellers import load_sellers
from .store import DEFAULT_WORKSPACE, Store, WorkspaceBusy, visitor_workspace
from .workflow import HUMAN, SiteBusy, Workflow, WorkflowConflict

MAX_WORKSPACES = 50
WORKSPACE_HEADER = "x-signalops-workspace"
WORKSPACE_COOKIE = "signalops_workspace"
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


def load_workflow(max_concurrent: int = 1) -> Workflow:
    load_dotenv(ROOT / ".env")
    database = Path(os.environ.get("SIGNALOPS_DB") or ROOT / "data" / "signalops.sqlite3")
    seller_dir = os.getenv("SIGNALOPS_SELLER_DIR")
    key = os.getenv("OPENAI_API_KEY")
    model_name = os.getenv("OPENAI_MODEL") or ("gpt-4o-mini" if key else None)
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    model = OpenAIClassifier(base, key, model_name) if key and model_name else None
    store = Store(database)
    store.initialize()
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
    workflow = load_workflow(config.max_concurrent)
    app.state.public = config
    app.state.workflow = workflow
    # Visitors must not be able to post into the operator's Slack or CRM, so public mode has no integrations.
    integrations = Integrations(workflow.store, config.enabled)
    app.state.integrations = integrations
    app.state.webhook = integrations.env_webhook  # The environment's defaults, used by the default workspace.
    app.state.crm = integrations.env_hubspot
    if not config.enabled:
        workflow.on_alerts = lambda campaign, alerts: deliver_alerts(
            integrations.webhook(campaign.workspace_id), workflow, campaign, alerts)
    if not any(item.is_sample for item in workflow.store.campaigns()):
        seed_demo(workflow)
    tasks = [asyncio.create_task(watch_loop(workflow))]
    if config.enabled:
        tasks.append(asyncio.create_task(clean_daily(workflow)))
    yield
    for task in tasks:
        task.cancel()


def deliver_alerts(hook: notify.Webhook | None, workflow: Workflow, campaign: Campaign, alerts: list[Alert]) -> None:
    if hook is None:  # This campaign's workspace has no webhook.
        return
    accounts = {item: account for item in {alert.account_id for alert in alerts}
                if (account := workflow.store.account(item)) is not None}
    hook.send(notify.alerts_event(campaign.name, alerts, accounts, workflow.store.workspace(campaign.workspace_id)))


async def watch_loop(workflow: Workflow) -> None:
    """Run watched campaigns when they are due. Runs execute in worker threads, like runs a person starts."""
    running: set[asyncio.Task] = set()  # Holds references so finished runs are not garbage-collected early.
    while True:
        await asyncio.sleep(monitor.tick_seconds())
        try:
            for run_id in await asyncio.to_thread(monitor.tick, workflow):
                task = asyncio.create_task(asyncio.to_thread(workflow.execute, run_id))
                running.add(task)
                task.add_done_callback(running.discard)
        except Exception as exc:  # A failed tick is retried on the next one; it must not stop the server.
            logging.getLogger("signalops.monitor").error("Monitoring tick failed (%s).", type(exc).__name__)


async def clean_daily(workflow: Workflow) -> None:
    """Public mode keeps visitor data for a day: clean at startup and then hourly."""
    while True:
        try:
            await asyncio.to_thread(public.cleanup, workflow, lambda: seed_demo(workflow))
        except Exception as exc:  # A failed pass is retried in an hour; it must not stop the server.
            logging.getLogger("signalops.public").error("Cleanup failed (%s).", type(exc).__name__)
        await asyncio.sleep(3600)


app = FastAPI(title="SignalOps AI", description="Local account research and human-reviewed outreach preparation.", lifespan=lifespan)


class HostCheck(TrustedHostMiddleware):
    """Reject unknown Host headers, except on the health check: Fly probes it by the machine's private IP."""

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] == "http" and scope["path"] == "/api/health":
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
    response = await call_next(request)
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


def current(request: Request) -> Workflow:
    return request.app.state.workflow


@app.exception_handler(ProviderError)
async def provider_error(request: Request, exc: ProviderError):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(WorkflowConflict)
async def workflow_error(request: Request, exc: WorkflowConflict):
    if isinstance(exc, SiteBusy) and config_of(request).enabled:
        return JSONResponse({"detail": "The demo is busy, try again in a minute."}, status_code=429)
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    """FastAPI's default echoes each rejected value back, which can be a token. Keep where and why, not what."""
    issues = [{key: value for key, value in item.items() if key in ("loc", "msg", "type")} for item in exc.errors()]
    return JSONResponse({"detail": issues}, status_code=422)


@app.exception_handler(LimitExceeded)
async def limit_error(request: Request, exc: LimitExceeded):
    return JSONResponse({"detail": str(exc)}, status_code=429)


def config_of(request: Request) -> PublicConfig:
    return request.app.state.public


@dataclass(frozen=True)
class Scope:
    """The workspace a request works in. In public mode it is the visitor's own, and the sample is shared."""

    workspace_id: str
    public: bool
    visitor: str | None = None

    def sees(self, campaign: Campaign) -> bool:
        return campaign.workspace_id == self.workspace_id or (self.public and campaign.is_sample)


def scope_of(request: Request) -> Scope:
    config = config_of(request)
    if config.enabled:  # The header and cookie are ignored: a visitor has exactly one workspace.
        visitor = visitor_hash(request, config)
        return Scope(visitor_workspace(visitor), True, visitor)
    # Header first (each dashboard tab sends its own), then ?workspace= (download links), then the cookie (first load).
    chosen = (request.headers.get(WORKSPACE_HEADER) or request.query_params.get("workspace")
              or request.cookies.get(WORKSPACE_COOKIE) or DEFAULT_WORKSPACE)
    if chosen != DEFAULT_WORKSPACE and not current(request).store.has_workspace(chosen):
        raise HTTPException(404, "Workspace was not found. Choose another workspace.")
    return Scope(chosen, False)


def visible_ids(request: Request, workflow: Workflow) -> set[str]:
    """Ids of the campaigns this request may see."""
    scope = scope_of(request)
    return workflow.store.campaign_ids(scope.workspace_id, include_sample=scope.public)


def require_visible_account(request: Request, workflow: Workflow, account_id: str) -> Account:
    account = workflow.store.account(account_id)
    if account is None or account.campaign_id not in visible_ids(request, workflow):
        raise HTTPException(404, "Account was not found.")
    return account


@contextmanager
def paid_action(request: Request, workflow: Workflow, live: bool = True) -> Iterator[None]:
    """Live actions spend search and model credits, so public mode limits them.

    A run is reserved atomically before the action and refunded if the action fails, so parallel requests cannot
    exceed the daily limits.
    """
    config = config_of(request)
    visitor = visitor_hash(request, config) if config.enabled and live else None
    if visitor:
        with workflow.store.connect(write=True) as connection:
            public.reserve(connection, config, visitor)
    try:
        yield
    except BaseException:
        if visitor:
            with workflow.store.connect(write=True) as connection:
                public.refund(connection, visitor)
        raise


def require_visible_draft(request: Request, workflow: Workflow, draft_id: str) -> Draft:
    """A draft whose campaign this request may see and change; anything else looks absent."""
    with workflow.store.connect() as connection:
        draft = workflow.store.read_draft(connection, draft_id)
        account = workflow.store.read_account(connection, draft.account_id) if draft else None
    if draft is None or account is None or account.campaign_id not in visible_ids(request, workflow):
        raise HTTPException(404, "Draft was not found.")
    return draft


# ---- Workspaces --------------------------------------------------------------------------------

def no_public_workspaces(request: Request) -> None:
    if config_of(request).enabled:
        raise HTTPException(403, "The public demo gives each visitor one workspace. Self-host SignalOps for client workspaces.")


@app.get("/api/workspaces")
def workspaces(request: Request, workflow: Workflow = Depends(current)) -> list[Workspace]:
    config = config_of(request)
    if config.enabled:
        scope = scope_of(request)
        count = len(workflow.store.campaigns(scope.workspace_id))
        return [Workspace(id=scope.workspace_id, name="Your demo workspace", created_at=now(), campaigns=count,
                          deletable=False)]
    return workflow.store.workspaces()


@app.post("/api/workspaces", status_code=201)
def create_workspace(payload: WorkspaceInput, request: Request, workflow: Workflow = Depends(current)) -> Workspace:
    no_public_workspaces(request)
    created = workflow.store.create_workspace(payload.name, MAX_WORKSPACES)
    if created is None:
        raise HTTPException(409, f"SignalOps keeps up to {MAX_WORKSPACES} workspaces. Delete one you no longer need.")
    return created


@app.patch("/api/workspaces/{workspace_id}")
def rename_workspace(workspace_id: str, payload: WorkspaceInput, request: Request,
                     workflow: Workflow = Depends(current)) -> Workspace:
    no_public_workspaces(request)
    if not workflow.store.rename_workspace(workspace_id, payload.name):
        raise HTTPException(404, "Workspace was not found.")
    found = workflow.store.workspace(workspace_id)
    assert found is not None
    return found


def integrations_of(request: Request) -> Integrations:
    return request.app.state.integrations


def known_workspace(request: Request, workflow: Workflow, workspace_id: str) -> None:
    no_public_workspaces(request)
    if not workflow.store.has_workspace(workspace_id):
        raise HTTPException(404, "Workspace was not found.")


@app.get("/api/workspaces/{workspace_id}/integrations")
def workspace_integrations(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> dict:
    """Which integrations a workspace uses. Never a token or a secret."""
    known_workspace(request, workflow, workspace_id)
    return integrations_of(request).status(workspace_id)


@app.put("/api/workspaces/{workspace_id}/integrations")
def save_workspace_integrations(workspace_id: str, payload: IntegrationsInput, request: Request,
                                workflow: Workflow = Depends(current)) -> dict:
    known_workspace(request, workflow, workspace_id)
    try:
        integrations_of(request).save(workspace_id, payload.model_dump())
    except VaultMissing as exc:
        raise HTTPException(503, "Set SIGNALOPS_SECRET_KEY and restart to store tokens for a workspace. Create one "
                                 'with: python -c "from cryptography.fernet import Fernet; '
                                 'print(Fernet.generate_key().decode())"') from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return integrations_of(request).status(workspace_id)


@app.delete("/api/workspaces/{workspace_id}", status_code=204)
def delete_workspace(workspace_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    no_public_workspaces(request)
    if workspace_id == DEFAULT_WORKSPACE:
        raise HTTPException(409, "The default workspace can be renamed but not deleted.")
    try:
        deleted = workflow.store.delete_workspace(workspace_id)
    except WorkspaceBusy as exc:
        raise HTTPException(409, "A campaign in this workspace is running. Delete it when the run finishes.") from exc
    if not deleted:
        raise HTTPException(404, "Workspace was not found.")
    return Response(status_code=204)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "product": "SignalOps AI"}


@app.get("/api/public")
def public_status(request: Request, workflow: Workflow = Depends(current)) -> dict[str, bool | int | None]:
    config = config_of(request)
    if not config.enabled:
        return {"enabled": False, "live_runs_left": None}
    with workflow.store.connect() as connection:
        left = public.remaining(connection, config, visitor_hash(request, config))
    return {"enabled": True, "live_runs_left": left}


@app.get("/api/settings")
def settings(request: Request, workflow: Workflow = Depends(current)) -> Settings:
    status = integrations_of(request).status(scope_of(request).workspace_id)
    return Settings(
        webhook=status["webhook"], crm=status["hubspot"], integrations_can_store=status["can_store"],
        integrations_need_reentry=status["needs_reentry"],
        mode="demo", search_configured=bool(workflow.live.tavily_key),
        model_configured=bool(workflow.model), model=workflow.model.model if workflow.model else None,
        limits={
            "max_accounts": 12, "max_sources_per_account": MAX_SOURCES, "concurrent_accounts": WORKERS,
            "request_timeout_seconds": HTTP_TIMEOUT, "max_response_bytes": MAX_BYTES, "max_provider_attempts": 2,
        },
        products=workflow.sellers["kong"].products,
        sellers=visible_sellers(request, workflow),
        signal_types=signal_types(),
    )


def visible_sellers(request: Request, workflow: Workflow) -> list[SellerProfile]:
    """Built-in profiles plus the current workspace's generated ones."""
    return [*workflow.sellers.values(), *workflow.store.seller_profiles(scope_of(request).workspace_id)]


@app.post("/api/sellers/generate", status_code=201)
def generate_seller(payload: SellerRequest, request: Request, workflow: Workflow = Depends(current)) -> SellerProfile:
    if workflow.model is None:
        raise HTTPException(503, "Building a profile from a website needs a model. Set OPENAI_API_KEY and restart.")
    scope = scope_of(request)
    with paid_action(request, workflow):
        try:
            profile = profiles.generate_profile(payload.website, workflow.model)
        except profiles.ModelUnavailable as exc:
            raise HTTPException(502, f"The model could not draft a profile ({exc}). Try again in a minute.") from exc
        workflow.store.save_seller_profile(profile, scope.visitor, scope.workspace_id)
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
    return updated


@app.delete("/api/sellers/{profile_id}", status_code=204)
def delete_seller(profile_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    own_generated_profile(request, workflow, profile_id)
    used = workflow.store.profile_usage(profile_id)[0]
    if used:
        raise HTTPException(409, f"{used} campaign(s) use this profile. It can be deleted when they are gone.")
    workflow.store.delete_seller_profile(profile_id)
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
    if payload.mode == "live":
        workflow.live.require_discovery_input(payload)
    config = config_of(request)
    scope = scope_of(request)
    if scope.visitor:
        with workflow.store.connect(write=True) as connection:
            public.reserve_campaign(connection, config, scope.visitor)
    return workflow.store.create_campaign(payload, owner=scope.visitor, workspace_id=scope.workspace_id)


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
    with paid_action(request, workflow, target.mode == "live"), workflow.store.connect(write=True) as connection:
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
        candidates = workflow.unique_candidates(campaign, workflow.provider(campaign).discover(campaign))
        workflow.persist_candidates(connection, campaign, candidates)
        workflow.store.write_campaign(connection, campaign)
    return workflow.store.accounts(campaign_id, within=visible_ids(request, workflow))


@app.post("/api/campaigns/{campaign_id}/run", status_code=202)
def run_campaign(
    campaign_id: str, background_tasks: BackgroundTasks, request: Request, workflow: Workflow = Depends(current),
) -> Run:
    campaign = get_campaign(campaign_id, request, workflow)
    with paid_action(request, workflow, campaign.mode == "live"):
        try:
            run = workflow.enqueue(campaign_id)
        except KeyError as exc:
            raise HTTPException(404, "Campaign was not found.") from exc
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
            403, "The public demo can watch your own offline demo campaigns. Self-host SignalOps to watch live research."
        )
    if payload.interval_hours == 1 and campaign.mode != "demo":
        raise HTTPException(422, "Hourly checks are for offline demo campaigns. Watch live research daily or weekly.")
    if config_of(request).enabled and payload.interval_hours != 1:
        raise HTTPException(422, "Public demo campaigns last a day, so they are checked hourly.")
    watch = monitor.new_watch(campaign_id, payload.interval_hours)
    existing = workflow.store.watch(campaign_id)
    if existing:
        watch = watch.model_copy(update={
            "created_at": existing.created_at, "last_checked_at": existing.last_checked_at,
            "last_run_id": existing.last_run_id,
        })
    workflow.store.save_watch(watch)
    return watch


@app.delete("/api/campaigns/{campaign_id}/watch", status_code=204)
def unwatch_campaign(campaign_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    get_campaign(campaign_id, request, workflow)
    workflow.store.delete_watch(campaign_id)
    return Response(status_code=204)


@app.get("/api/alerts")
def alerts(request: Request, campaign_id: str | None = None, unread: bool = False,
           workflow: Workflow = Depends(current)) -> list[Alert]:
    visible = visible_ids(request, workflow)
    if campaign_id and campaign_id not in visible:
        return []
    return [item for item in workflow.store.alerts(campaign_id, unread, limit=1000) if item.campaign_id in visible][:200]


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
    with paid_action(request, workflow, campaign.mode == "live"):
        run = workflow.enqueue(prior.campaign_id, retry_id=run_id)
    background_tasks.add_task(workflow.execute, run.id)
    return run


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: str, request: Request, workflow: Workflow = Depends(current)) -> Run:
    get_run(run_id, request, workflow)  # Another workspace's run looks absent.
    try:
        return workflow.cancel(run_id)
    except KeyError as exc:
        raise HTTPException(404, "Run was not found.") from exc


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
    for item in workflow.store.accounts(within=visible_ids(request, workflow)):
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
                 accept_unsourced: bool = False) -> Draft:
    store = workflow.store
    with store.connect(write=True) as connection:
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
        crew.recheck(draft, account)
        if operation == "approve":
            if account.research_status != "researched" or draft.review.status != "pass":
                raise HTTPException(409, "Resolve verification issues and complete research before approval. " + " ".join(draft.review.issues))
            if draft.status == "approved":
                return draft
            # The checker can miss a real source, so an unsourced line is a warning. A person must accept it knowingly.
            unsourced = [line.text for line in draft.review.lines if line.kind == "unsupported"]
            if unsourced and not accept_unsourced:
                raise HTTPException(409, "These lines have no source: " + " ".join(unsourced) + " Edit them, or accept them to approve.")
            draft.status = "approved"
            draft.approved_at = now()
            draft.confirmed_lines = unsourced
        else:
            draft.status = "pending"
            draft.approved_at = None
            draft.confirmed_lines = []
            if operation != "unapprove":  # Undoing an approval leaves the text, and so the version, as it was.
                draft.version += 1
        draft.updated_at = now()
        store.write_draft(connection, draft)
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
    require_visible_draft(request, workflow, draft_id)
    return revise_draft(draft_id, workflow, "edit", payload.body)


@app.post("/api/drafts/{draft_id}/approve")
def approve_draft(
    draft_id: str, request: Request, background_tasks: BackgroundTasks, accept_unsourced: bool = False,
    workflow: Workflow = Depends(current),
) -> Draft:
    prior = require_visible_draft(request, workflow, draft_id)
    draft = revise_draft(draft_id, workflow, "approve", accept_unsourced=accept_unsourced)
    workspace_id = scope_of(request).workspace_id
    hook = integrations_of(request).webhook(workspace_id)
    if hook and prior and prior.status != "approved" and draft.status == "approved":
        account = workflow.store.account(draft.account_id)
        if account:
            workspace = workflow.store.workspace(workspace_id)
            background_tasks.add_task(hook.send, notify.draft_event(account, draft, workspace))
    hubspot = integrations_of(request).hubspot(workspace_id)
    if hubspot and prior and prior.status != "approved" and draft.status == "approved":
        account = workflow.store.account(draft.account_id)
        if account and account.mode == "live":
            background_tasks.add_task(background_crm, hubspot, workflow, account, draft,
                                      hubspot is integrations_of(request).env_hubspot)
    return draft


@app.post("/api/drafts/{draft_id}/unapprove")
def unapprove_draft(draft_id: str, request: Request, workflow: Workflow = Depends(current)) -> Draft:
    """Put an approved draft back in the review queue. Anything already sent to a webhook or CRM stays there."""
    require_visible_draft(request, workflow, draft_id)
    return revise_draft(draft_id, workflow, "unapprove")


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
        return send_to_crm(hubspot, workflow, account, draft, hubspot is integrations_of(request).env_hubspot)
    except crm.CrmError as exc:
        raise HTTPException(409 if account.mode != "live" or draft.status != "approved" else 502, str(exc)) from exc


@app.get("/api/crm/syncs")
def crm_syncs(account_id: str, request: Request, workflow: Workflow = Depends(current)) -> list[CrmSync]:
    require_visible_account(request, workflow, account_id)
    return workflow.store.crm_syncs(account_id)


@app.post("/api/integrations/webhook/test")
def test_webhook(request: Request) -> dict[str, bool]:
    hook = integrations_of(request).webhook(scope_of(request).workspace_id)
    if hook is None:
        raise HTTPException(404, "No webhook is configured for this workspace. Add one in Settings.")
    return {"delivered": hook.send({"event": "test", "at": now()})}


@app.post("/api/drafts/{draft_id}/regenerate")
def regenerate_draft(draft_id: str, request: Request, workflow: Workflow = Depends(current)) -> Draft:
    require_visible_draft(request, workflow, draft_id)
    return revise_draft(draft_id, workflow, "regenerate")


EXPORT_FIELDS = (
    "campaign_id", "account_id", "account", "domain", "mode", "score", "priority", "channel",
    "status", "approved_at", "body", "evidence_ids", "evidence_urls",
)


SEQUENCER_FIELDS = (
    "email", "first_name", "last_name", "company_name", "website", "suggested_role", "fit_score", "email_subject",
    "email_body", "follow_up_subject", "follow_up_body", "linkedin_message", "source_urls", "mode",
)


SEQUENCER_CHANNELS: tuple[Channel, ...] = ("email", "follow_up", "linkedin")


def split_subject(body: str) -> tuple[str, str]:
    first, _, rest = body.partition("\n")
    return (first[8:].strip(), rest.strip()) if first.startswith("Subject:") else ("", body)


def sequencer_row(account: Account) -> dict[str, str | int | None] | None:
    """One row per account, as sequencers import it. Contact fields stay empty: SignalOps never guesses a person."""
    approved = {draft.channel: draft for draft in account.drafts if draft.status == "approved"}
    used = [approved[key] for key in SEQUENCER_CHANNELS if key in approved]
    if not used:
        return None
    subject, body = split_subject(approved["email"].body) if "email" in approved else ("", "")
    next_subject, next_body = split_subject(approved["follow_up"].body) if "follow_up" in approved else ("", "")
    cited = {item for draft in used for item in draft.evidence_ids}
    return {
        "email": "", "first_name": "", "last_name": "", "company_name": account.name, "website": account.domain,
        "suggested_role": account.action.persona if account.action else None, "fit_score": account.score,
        "email_subject": subject, "email_body": body, "follow_up_subject": next_subject, "follow_up_body": next_body,
        "linkedin_message": approved["linkedin"].body if "linkedin" in approved else "",
        "source_urls": " | ".join(item.url for item in account.evidence if item.id in cited), "mode": account.mode,
    }


def csv_file(fields: tuple[str, ...], rows: list[dict[str, str | int | None]], headers: dict[str, str]) -> Response:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows({key: csv_value(value) for key, value in row.items()} for row in rows)
    return Response(output.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)


def csv_value(value: str | int | None) -> str | int | None:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    if isinstance(value, str) and value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def export_slug(request: Request, workflow: Workflow) -> str:
    """The workspace's name as a file-name part, so exports for different clients don't collide."""
    scope = scope_of(request)
    found = None if scope.public else workflow.store.workspace(scope.workspace_id)
    name = found.name if found else "demo"
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:40] or "workspace"


@app.get("/api/export")
def export(
    request: Request, format: Literal["csv", "json", "sequencer"] = "csv", approved_only: bool = True, campaign_id: str | None = None,
    account_id: str | None = None, draft_id: str | None = None, workflow: Workflow = Depends(current),
) -> Response:
    store = workflow.store
    visible = visible_ids(request, workflow)
    with store.snapshot() as connection:
        records = [record for item in store.account_ids(connection, campaign_id, account_id)
                   if (record := store.read_account(connection, item)) is not None and record.campaign_id in visible]
    if format == "sequencer":
        name = f"signalops-{export_slug(request, workflow)}-sequencer.csv"
        return csv_file(SEQUENCER_FIELDS, [row for account in records if (row := sequencer_row(account))],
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
    return seed_demo(workflow, replace=True)


@app.get("/api/demo/evidence/{evidence_id}", response_class=HTMLResponse)
def fixture_evidence(evidence_id: str, workflow: Workflow = Depends(current)) -> HTMLResponse:
    for summary in workflow.store.accounts():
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


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(WEB / "home.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(WEB / "favicon.ico", media_type="image/x-icon")


@app.get("/app", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=WEB, check_dir=False), name="static")
