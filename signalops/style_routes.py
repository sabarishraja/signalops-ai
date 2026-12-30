"""Routes for a workspace's writing rules."""

from fastapi import APIRouter, Depends, Request

from . import style
from .access import config_of, current, record, scope_of
from .models import WritingRules, WritingRulesSaved
from .workflow import Workflow

router = APIRouter()


@router.get("/api/writing-rules")
def writing_rules(request: Request, workflow: Workflow = Depends(current)) -> WritingRules:
    return workflow.store.writing_rules(scope_of(request).workspace_id)


@router.put("/api/writing-rules")
def save_writing_rules(payload: WritingRules, request: Request, workflow: Workflow = Depends(current)) -> WritingRulesSaved:
    """Save them and check every waiting draft again. Approved drafts, and the sample demo visitors share, stay as they are."""
    workspace_id, store = scope_of(request).workspace_id, workflow.store
    held = 0
    with store.connect(write=True) as connection:
        changed = store.read_writing_rules(connection, workspace_id) != payload
        store.write_writing_rules(connection, workspace_id, payload)
        for draft in store.waiting_drafts(connection, workspace_id, include_sample=not config_of(request).enabled):
            if style.apply(draft, payload):
                store.write_draft(connection, draft)
            held += bool(style.breaks(draft))
    if changed:
        record(request, "workspace.rules_changed", workspace_id, style.summary(payload))
    return WritingRulesSaved(rules=payload, held=held)
