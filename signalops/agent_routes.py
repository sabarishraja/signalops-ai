"""Routes for seeing the agents, making scouts, and judging what they found."""

import sqlite3
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from . import contact_routes, roster, scouts, sources
from .access import config_of, current, record, require_visible_account, scope_of, visible_ids
from .models import (
    AgentDetail, AgentTurn, AgentView, Campaign, CampaignAgents, MarkCheck, Match, Scout, ScoutChange, ScoutInput, ScoutTrial, Verdict, VerdictInput, now,
)
from .workflow import Workflow, WorkflowConflict

router = APIRouter()
MAX_MATCHES = 25


def _views(request: Request, workflow: Workflow) -> list[AgentView]:
    store, visible = workflow.store, visible_ids(request, workflow)
    made = store.scouts(scope_of(request).workspace_id)
    running: dict[str, list[str]] = {}
    for campaign in store.campaigns(scope_of(request).workspace_id):
        for key in campaign.agents:
            running.setdefault(key, []).append(campaign.name)
    return roster.views(made, [step for step, _ in store.steps(visible)], store.verdicts_in(visible), store.drafts_in(visible), running)


def _own(request: Request, workflow: Workflow, scout_id: str) -> Scout:
    found = next((item for item in workflow.store.scouts(scope_of(request).workspace_id) if item.id == scout_id), None)
    if found is None:
        raise HTTPException(404, "Agent was not found. Built-in agents cannot be changed.")
    return found


def _checked(request: Request, workflow: Workflow, payload: ScoutInput, except_id: str = "") -> None:
    names = [item.name for item in workflow.store.scouts(scope_of(request).workspace_id) if item.id != except_id]
    try:
        scouts.check(payload, names)
    except scouts.ScoutRejected as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/agents")
def list_agents(request: Request, workflow: Workflow = Depends(current)) -> list[AgentView]:
    return _views(request, workflow)


@router.get("/api/agents/{key}")
def agent(key: str, request: Request, workflow: Workflow = Depends(current)) -> AgentDetail:
    found = next((item for item in _views(request, workflow) if item.key == key), None)
    if found is None:
        raise HTTPException(404, "Agent was not found.")
    store, visible = workflow.store, visible_ids(request, workflow)
    stage = next((item.stage for item in roster.BUILT_IN if item.key == key), None)
    names = {item.id: item.name for item in store.accounts(within=visible)}
    campaigns = {item.id: item.name for item in store.campaigns() if item.id in visible}
    mine = [(step, campaign) for step, campaign in store.steps(visible)
            if (step.agent_id == key if found.scout else step.name == stage and not step.agent_id)]
    turns = [AgentTurn(account_id=step.account_id if step.account_id in names else None, account=names.get(step.account_id or "", ""),
                       campaign=campaigns.get(campaign, ""), status=step.status, summary=step.summary, error=step.error,
                       at=step.finished_at or step.started_at, duration_ms=step.duration_ms, trace=step.trace)
             for step, campaign in mine[:roster.RECENT]]
    return AgentDetail(**found.model_dump(), turns=turns, rules=roster.rules() if key == roster.SIGNALS_KEY else [])


@router.get("/api/sources")
def list_sources(request: Request, workflow: Workflow = Depends(current)) -> list[dict[str, str]]:
    """Every place the agents look, and the ones they never do."""
    return sources.catalog(bool(workflow.live.tavily_key), workflow.model is not None, contact_routes.hunter_of(request) is not None)


@router.get("/api/scouts/templates")
def scout_templates() -> list[ScoutInput]:
    return scouts.TEMPLATES


@router.post("/api/scouts", status_code=201)
def make_scout(payload: ScoutInput, request: Request, workflow: Workflow = Depends(current)) -> Scout:
    _checked(request, workflow, payload)
    stamp = now()
    scout = Scout(**payload.model_dump(), id=str(uuid4()), created_at=stamp, updated_at=stamp)
    if not workflow.store.add_scout(scope_of(request).workspace_id, scout, scouts.MAX_SCOUTS):
        raise HTTPException(409, f"A workspace keeps up to {scouts.MAX_SCOUTS} agents of its own. Delete one you no longer need.")
    record(request, "agent.created", scout.id, scout.name)
    return scout


@router.post("/api/scouts/try")
def try_scout(payload: ScoutInput, request: Request, workflow: Workflow = Depends(current)) -> ScoutTrial:
    """What the phrases find in sources already stored here. It calls nothing outside and costs nothing."""
    trial = ScoutTrial(accounts=0, sources=0, matches=[], turned_down=[])
    companies: set[str] = set()
    seen: set[tuple[str, str, str]] = set()  # Two campaigns can hold the same page of the same company.
    for summary in workflow.store.accounts(within=visible_ids(request, workflow)):
        account = workflow.store.account(summary.id)
        if account is None or not account.evidence:
            continue
        companies.add(account.domain)
        fresh = [item for item in account.evidence if (account.domain, item.url, item.excerpt) not in seen]
        seen.update((account.domain, item.url, item.excerpt) for item in fresh)
        trial.sources += len(scouts.readable(payload, fresh))
        found, refused = scouts.by_phrase(payload, fresh)
        for item in fresh:
            place = {"account_id": account.id, "account": account.name, "title": item.title, "url": item.url}
            if item.id in found and len(trial.matches) < MAX_MATCHES:
                trial.matches.append(Match(**place, quote=found[item.id]))
            elif item.id in refused and len(trial.turned_down) < MAX_MATCHES:
                trial.turned_down.append(Match(**place, quote=refused[item.id][0], reason=refused[item.id][1]))
    trial.accounts = len(companies)
    return trial


@router.post("/api/scouts/{scout_id}/check")
def check_scout(scout_id: str, payload: ScoutInput, request: Request, workflow: Workflow = Depends(current)) -> MarkCheck:
    """What an edit does with the signals people marked for this agent. It saves nothing and calls nothing outside."""
    saved, visible = _own(request, workflow, scout_id), visible_ids(request, workflow)
    accounts = {item.id: (item.name, item.domain) for item in workflow.store.accounts(within=visible)}
    return scouts.check_marks(payload, saved, workflow.store.verdicts_in(visible), accounts)


@router.put("/api/scouts/{scout_id}")
def edit_scout(scout_id: str, payload: ScoutInput, request: Request, workflow: Workflow = Depends(current)) -> Scout:
    prior = _own(request, workflow, scout_id)
    _checked(request, workflow, payload, scout_id)
    if payload == ScoutInput(**prior.model_dump(include=set(ScoutInput.model_fields))):
        return prior
    updated = Scout(**payload.model_dump(), id=prior.id, version=prior.version + 1, enabled=prior.enabled,
                    created_at=prior.created_at, updated_at=now())
    if not workflow.store.update_scout(scope_of(request).workspace_id, updated):
        raise HTTPException(404, "Agent was not found.")
    record(request, "agent.changed", scout_id, f"{updated.name}, version {updated.version}")
    return updated


@router.patch("/api/scouts/{scout_id}")
def pause_scout(scout_id: str, payload: ScoutChange, request: Request, workflow: Workflow = Depends(current)) -> Scout:
    updated = _own(request, workflow, scout_id).model_copy(update={"enabled": payload.enabled, "updated_at": now()})
    if not workflow.store.update_scout(scope_of(request).workspace_id, updated):
        raise HTTPException(404, "Agent was not found.")
    record(request, "agent.resumed" if payload.enabled else "agent.paused", scout_id, updated.name)
    return updated


@router.delete("/api/scouts/{scout_id}", status_code=204)
def delete_scout(scout_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    scout = _own(request, workflow, scout_id)
    workflow.store.delete_scout(scope_of(request).workspace_id, scout_id)
    record(request, "agent.deleted", scout_id, scout.name)
    return Response(status_code=204)


def check_agents(request: Request, workflow: Workflow, wanted: list[str]) -> None:
    """Every id must be one of this workspace's scouts."""
    if len(set(wanted)) != len(wanted) or set(wanted) - {item.id for item in workflow.store.scouts(scope_of(request).workspace_id)}:
        raise HTTPException(422, "Choose agents from this workspace.")


@router.put("/api/campaigns/{campaign_id}/agents")
def set_campaign_agents(campaign_id: str, payload: CampaignAgents, request: Request, workflow: Workflow = Depends(current)) -> Campaign:
    """Which scouts work in a campaign. It applies from its next run."""
    scope = scope_of(request)
    check_agents(request, workflow, payload.agents)

    def change(connection: sqlite3.Connection) -> Campaign:
        campaign = workflow.store.read_campaign(connection, campaign_id)
        if campaign is None or not scope.sees(campaign):
            raise HTTPException(404, "Campaign was not found.")
        if campaign.is_sample and config_of(request).enabled:
            raise HTTPException(403, "The sample is shared by every visitor. Create your own campaign to add agents.")
        if workflow.active(connection, campaign_id):
            raise WorkflowConflict("Wait for this campaign run to finish before changing its agents.")
        campaign.agents = payload.agents
        workflow.store.write_campaign(connection, campaign)
        return campaign

    with workflow.store.connect(write=True) as connection:
        campaign = change(connection)
    record(request, "campaign.agents_changed", campaign_id, f"{campaign.name}, {len(payload.agents)} agent(s)")
    return campaign


@router.get("/api/accounts/{account_id}/verdicts")
def verdicts(account_id: str, request: Request, workflow: Workflow = Depends(current)) -> list[Verdict]:
    require_visible_account(request, workflow, account_id)
    return workflow.store.verdicts(account_id)


@router.put("/api/accounts/{account_id}/signals/{signal_id}/verdict")
def judge_signal(account_id: str, signal_id: str, payload: VerdictInput, request: Request,
                 workflow: Workflow = Depends(current)) -> list[Verdict]:
    """Say whether a signal is right. A wrong one is left out from the next run, until it has a source it did not cite."""
    account = require_visible_account(request, workflow, account_id)
    campaign = workflow.store.campaign(account.campaign_id)
    if campaign and campaign.is_sample and config_of(request).enabled:
        raise HTTPException(403, "The sample is shared by every visitor. Create your own campaign to judge its signals.")
    signal = next((item for item in account.signals if item.id == signal_id), None)
    prior = next((item for item in workflow.store.verdicts(account_id) if item.signal_id == signal_id), None)
    if signal is None and prior is None:
        raise HTTPException(404, "Signal was not found.")
    with workflow.store.connect(write=True) as connection:
        if payload.verdict is None:
            workflow.store.clear_verdict(connection, account_id, signal_id)
        elif signal is None:
            raise HTTPException(409, "This signal is no longer on the account.")
        else:
            cited, rejected = set(signal.evidence_ids), set(prior.rejected if prior else ())
            workflow.store.set_verdict(connection, Verdict(
                account_id=account_id, signal_id=signal_id, signal=signal.category, agent_id=signal.agent_id or roster.SIGNALS_KEY,
                verdict=payload.verdict, evidence_ids=sorted(cited),
                rejected=sorted(rejected | cited if payload.verdict == "wrong" else rejected - cited),
                sentences=scouts.judged_sentences(account, signal), at=now()))
    record(request, "signal.judged", account_id, f"{signal.category if signal else 'Signal'} at {account.name}: {payload.verdict or 'mark removed'}")
    return workflow.store.verdicts(account_id)
