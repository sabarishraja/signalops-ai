"""Routes for the weekly digest and for how long a workspace keeps its campaigns."""

import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from . import accounts, retention, updates
from .access import actor_of, current, person, require_role
from .account_routes import accounts_on
from .models import KEEP_DAYS, DigestInput, DigestSetting, RetentionInput, RetentionPreview, User, Workspace
from .workflow import Workflow

router = APIRouter(dependencies=[Depends(accounts_on)])
PAGE = Path(__file__).resolve().parents[1] / "web" / "unsubscribe.html"


@router.get("/api/me/digest")
def digest(workflow: Workflow = Depends(current), user: User = Depends(person)) -> DigestSetting:
    next_at = workflow.store.digest_at(user.id)
    return DigestSetting(weekly=next_at is not None, next_at=next_at)


@router.put("/api/me/digest")
def choose_digest(payload: DigestInput, workflow: Workflow = Depends(current), user: User = Depends(person)) -> DigestSetting:
    time = accounts.moment()
    workflow.store.set_digest(user.id, payload.weekly, time.isoformat(), updates.next_monday(time).isoformat())
    return digest(workflow, user)


def unsubscribe_page(step: str, status: int = 200) -> HTMLResponse:
    """web/unsubscribe.html holds every step. The others are cut."""
    page = PAGE.read_text(encoding="utf-8")
    for other in {"ask", "done", "gone"} - {step}:
        page = re.sub(rf"[ \t]*<!--{other}-->.*?<!--/{other}-->\n?", "", page, flags=re.S)
    return HTMLResponse(page, status, headers={"Cache-Control": "no-store"})


@router.get("/unsubscribe", include_in_schema=False)
def ask_to_unsubscribe() -> HTMLResponse:
    """Only asks: mail scanners open links to check them."""
    return unsubscribe_page("ask")


@router.post("/unsubscribe", include_in_schema=False)
def unsubscribe(token: str = "", workflow: Workflow = Depends(current)) -> HTMLResponse:
    """From the page's button or a mail app's own (RFC 8058). The token is the permission, so nobody has to sign in."""
    return unsubscribe_page("done") if workflow.store.unsubscribe(accounts.digest(token)) else unsubscribe_page("gone", 404)


@router.get("/api/workspaces/{workspace_id}/retention")
def preview_retention(workspace_id: str, days: int, request: Request, workflow: Workflow = Depends(current)) -> RetentionPreview:
    """What would be deleted at this setting. Nothing is saved."""
    require_role(request, workspace_id, "owner")
    if days not in KEEP_DAYS:
        raise HTTPException(422, "Choose 30, 90, 180 or 365 days.")
    return retention.preview(workflow.store, workspace_id, days)


@router.put("/api/workspaces/{workspace_id}/retention")
def set_retention(workspace_id: str, payload: RetentionInput, request: Request, workflow: Workflow = Depends(current)) -> Workspace:
    require_role(request, workspace_id, "owner")
    actor = actor_of(request)
    assert actor
    retention.save(workflow.store, workspace_id, payload.keep_days, actor)
    found = workflow.store.workspace(workspace_id)
    assert found is not None
    return found
