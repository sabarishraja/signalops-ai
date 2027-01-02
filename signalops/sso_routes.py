"""Routes for single sign-on: signing in, a company's settings and the operator's approvals. Service mode only."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .access import SESSION_COOKIE, accounts_config, accounts_of, actor_of, config_of, current, person, require_role
from .accounts import Refused
from .dns_lookup import DnsDown
from .integrations import VaultMissing
from .models import CompanyDetail, DomainInput, EmailInput, SsoChange, SsoInput
from .oidc import Problem
from .public import visitor_hash
from .sso import CALLBACK, SESSION_LIFETIME, STATE_LIFETIME, NotFound, Sso
from .store import Actor

SSO_COOKIE = "signalops_sso"
COOKIE_PATH = "/api/auth/sso"


def service_only(request: Request) -> None:
    if not accounts_config(request).companies:
        raise HTTPException(404, "Single sign-on is for registered companies, and this server has none.")


router = APIRouter(dependencies=[Depends(service_only)])


def sso_of(request: Request) -> Sso:
    return Sso(accounts_of(request), request.app.state.integrations.vault)


# ---- Signing in ----------------------------------------------------------------------------------

@router.post("/api/auth/sso/lookup")
def lookup(payload: EmailInput, request: Request, sso: Sso = Depends(sso_of)) -> dict[str, bool]:
    """Whether the address's domain uses single sign-on. It depends on the domain alone, so it says nothing about the person."""
    sso.limit(visitor_hash(request, config_of(request)))
    return {"sso": sso.offered(payload.email)}


@router.post("/api/auth/sso/start")
def start(payload: EmailInput, request: Request, sso: Sso = Depends(sso_of)) -> JSONResponse:
    sso.limit(visitor_hash(request, config_of(request)))
    try:
        url, cookie = sso.start(payload.email)
    except Problem as exc:
        raise HTTPException(404 if exc.code == "domain" else 502, "This address does not use single sign-on." if exc.code == "domain"
                            else "Your company's sign-in provider could not be reached. Try again, or ask your administrator.") from exc
    response = JSONResponse({"url": url})
    # Lax, not Strict: the provider sends the browser back from another site.
    response.set_cookie(SSO_COOKIE, cookie, max_age=int(STATE_LIFETIME.total_seconds()), httponly=True, samesite="lax",
                        secure=accounts_config(request).secure, path=COOKIE_PATH)
    return response


@router.get(CALLBACK)
def callback(request: Request, state: str = "", code: str = "", error: str = "", iss: str = "", sso: Sso = Depends(sso_of)) -> Response:
    """Where the provider sends the browser back. It only ever goes on to the app or the sign-in page."""
    secure = accounts_config(request).secure
    try:
        session = sso.finish(state, code, error, iss, request.cookies.get(SSO_COOKIE, ""), request.headers.get("user-agent", ""))
    except Problem as exc:
        response = RedirectResponse(f"/signin#sso={exc.code}", 303)
    else:
        response = RedirectResponse("/app", 303)
        response.set_cookie(SESSION_COOKIE, session, max_age=int(SESSION_LIFETIME.total_seconds()), httponly=True, samesite="lax", secure=secure, path="/")
    response.delete_cookie(SSO_COOKIE, path=COOKIE_PATH, httponly=True, samesite="lax", secure=secure)
    return response


# ---- A company's settings --------------------------------------------------------------------------

def company_owner(workspace_id: str, request: Request, sso: Sso = Depends(sso_of)) -> str:
    """The company an owner of its first workspace speaks for."""
    require_role(request, workspace_id, "owner")
    person(request)
    company_id = sso.is_home(workspace_id)
    if company_id is None:
        raise HTTPException(403, "Only an owner of your company's first workspace can change single sign-on.")
    return company_id


def actor(request: Request) -> Actor:
    found = actor_of(request)
    assert found
    return found


@router.get("/api/workspaces/{workspace_id}/sso")
def settings(workspace_id: str, request: Request, sso: Sso = Depends(sso_of)) -> dict:
    require_role(request, workspace_id, "owner")
    company_id = sso.is_home(workspace_id)
    return sso.status(company_id) if company_id else {"home": False}


@router.put("/api/workspaces/{workspace_id}/sso")
def save(payload: SsoInput, request: Request, company_id: str = Depends(company_owner), sso: Sso = Depends(sso_of)) -> dict:
    try:
        sso.save(company_id, payload, actor(request))
    except VaultMissing as exc:
        raise HTTPException(503, "Single sign-on is not available on this server yet. Contact SignalOps.") from exc
    except Problem as exc:
        raise HTTPException(422, exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return sso.status(company_id)


@router.patch("/api/workspaces/{workspace_id}/sso")
def change(payload: SsoChange, request: Request, company_id: str = Depends(company_owner), sso: Sso = Depends(sso_of)) -> dict:
    try:
        sso.change(company_id, payload, actor(request))
    except Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    return sso.status(company_id)


@router.delete("/api/workspaces/{workspace_id}/sso")
def remove(request: Request, company_id: str = Depends(company_owner), sso: Sso = Depends(sso_of)) -> dict:
    sso.remove(company_id, actor(request))
    return sso.status(company_id)


@router.post("/api/workspaces/{workspace_id}/domains", status_code=201)
def ask_domain(payload: DomainInput, company_id: str = Depends(company_owner), sso: Sso = Depends(sso_of)) -> dict:
    """Start proving an email domain. The answer holds the DNS record to add."""
    try:
        sso.ask_domain(company_id, payload.domain)
    except Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return sso.status(company_id)


@router.post("/api/workspaces/{workspace_id}/domains/{domain}/check")
def check_domain(domain: str, request: Request, company_id: str = Depends(company_owner), sso: Sso = Depends(sso_of)) -> dict:
    try:
        sso.check_domain(company_id, domain, actor(request))
    except NotFound as exc:
        raise HTTPException(404, "There is no open code for that domain. Add the domain again.") from exc
    except Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    except DnsDown as exc:
        raise HTTPException(502, "DNS did not answer. Try again in a few minutes.") from exc
    return sso.status(company_id)


@router.delete("/api/workspaces/{workspace_id}/domains/{domain}")
def cancel_domain(domain: str, company_id: str = Depends(company_owner), sso: Sso = Depends(sso_of)) -> dict:
    if not sso.cancel_domain(company_id, domain):
        raise HTTPException(404, "There is no open code for that domain.")
    return sso.status(company_id)


# ---- The operator ----------------------------------------------------------------------------------

def detail(request: Request, company_id: str) -> CompanyDetail:
    found = current(request).store.company_detail(company_id)
    if found is None:
        raise HTTPException(404, "Company was not found.")
    return found


def operator(request: Request) -> Actor:
    return "operator", person(request).id, ""


@router.post("/api/operator/companies/{company_id}/domains", status_code=201)
def approve_domain(company_id: str, payload: DomainInput, request: Request, sso: Sso = Depends(sso_of)) -> CompanyDetail:
    """Let a company's identity provider speak for an email domain. Check that the company owns it first."""
    detail(request, company_id)
    try:
        sso.approve_domain(company_id, payload.domain, operator(request))
    except Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return detail(request, company_id)


@router.delete("/api/operator/companies/{company_id}/domains/{domain}")
def remove_domain(company_id: str, domain: str, request: Request, sso: Sso = Depends(sso_of)) -> CompanyDetail:
    if not sso.remove_domain(company_id, domain, operator(request)):
        raise HTTPException(404, "That domain is not approved for this company.")
    return detail(request, company_id)


@router.post("/api/operator/companies/{company_id}/allow-links")
def allow_links(company_id: str, request: Request, sso: Sso = Depends(sso_of)) -> CompanyDetail:
    """Stop requiring single sign-on, for a company locked out by its own provider."""
    detail(request, company_id)
    sso.allow_links(company_id, operator(request))
    return detail(request, company_id)
