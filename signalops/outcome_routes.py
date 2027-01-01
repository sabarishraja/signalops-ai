"""Routes for what happened to approved messages. A person records it, and the Results page counts it."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .access import actor_of, current, require_changeable_draft, require_visible_account, scope_of, visible_ids
from .account_routes import draft_label
from .models import SENT_CHANNELS, Outcome, OutcomeInput, OutcomeKind, Results, now
from .workflow import Workflow

router = APIRouter()
WORDS: dict[OutcomeKind, str] = {"sent": "Sent, no answer yet", "replied": "Replied", "meeting": "Meeting booked", "declined": "Said no"}


@router.get("/api/accounts/{account_id}/outcomes")
def outcomes(account_id: str, request: Request, workflow: Workflow = Depends(current)) -> list[Outcome]:
    require_visible_account(request, workflow, account_id)
    return workflow.store.outcomes(account_id)


@router.put("/api/drafts/{draft_id}/outcome")
def record_outcome(draft_id: str, payload: OutcomeInput, request: Request, workflow: Workflow = Depends(current)) -> Outcome:
    """Say what happened to a message. Only an approved one can get a first record. After that the answer can arrive when
    the approval was taken back or research rewrote the draft, so the record still changes, and keeps the version and the
    signal of the message that went out."""
    draft = require_changeable_draft(request, workflow, draft_id)
    label, actor, store = draft_label(workflow, draft), actor_of(request), workflow.store
    with store.connect(write=True) as connection:
        found = store.read_draft(connection, draft_id)  # Again: a run or an edit may have changed it since.
        account = store.read_account(connection, found.account_id) if found else None
        if found is None or account is None:
            raise HTTPException(404, "Draft was not found.")
        if found.channel not in SENT_CHANNELS:
            raise HTTPException(409, "This draft is for your own team. It is never sent, so it has no result.")
        prior = store.read_outcome(connection, draft_id)
        if prior is None and found.status != "approved":
            raise HTTPException(409, "Approve this draft before you record what happened to it.")
        if prior is None and found.version != payload.version:
            raise HTTPException(409, "This draft changed after you opened it. Reload the page, then record what happened.")
        if prior is None and workflow.active(connection, account.campaign_id):  # Its signals are being found again.
            raise HTTPException(409, "Wait for this campaign run to finish, then record what happened.")
        if prior and prior.kind == payload.kind:
            return prior
        outcome = Outcome(
            draft_id=draft_id, account_id=account.id, version=prior.version if prior else found.version, channel=found.channel,
            signal=prior.signal if prior else account.strongest_signal or "", kind=payload.kind, recorded_at=now(),
            actor=None if actor is None or actor[0] == "local" else ("key:" if actor[0] == "key" else "") + actor[1])
        store.write_outcome(connection, outcome)
        if actor:
            store.write_event(connection, scope_of(request).workspace_id, actor, "draft.outcome_recorded", draft_id, f"{label}: {WORDS[payload.kind]}")
    return outcome


@router.delete("/api/drafts/{draft_id}/outcome", status_code=204)
def clear_outcome(draft_id: str, request: Request, workflow: Workflow = Depends(current)) -> Response:
    """Take the record back, whatever became of the draft since. There may be none."""
    draft = require_changeable_draft(request, workflow, draft_id)
    label, actor, store = draft_label(workflow, draft), actor_of(request), workflow.store
    with store.connect(write=True) as connection:
        prior = store.read_outcome(connection, draft_id)
        if prior:
            store.clear_outcome(connection, draft_id)
            if actor:
                store.write_event(connection, scope_of(request).workspace_id, actor, "draft.outcome_cleared", draft_id, f"{label}: {WORDS[prior.kind]}")
    return Response(status_code=204)


@router.get("/api/results")
def results(request: Request, campaign_id: str | None = None, workflow: Workflow = Depends(current)) -> Results:
    visible = visible_ids(request, workflow)
    if campaign_id and campaign_id not in visible:
        raise HTTPException(404, "Campaign was not found.")
    return workflow.store.results({campaign_id} if campaign_id else visible)
