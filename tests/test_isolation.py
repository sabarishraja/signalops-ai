"""One company asks every route the app has for another company's records, by their real ids.

The routes come from the app, so a new one is tested from its first day. It fails here with 422 until BODIES says what a
good request looks like, because a refusal of the body would hide whether the record is protected.
"""

import re

import pytest
from fastapi.routing import APIRoute

from signalops.models import CampaignInput
from tests.people import invite
from tests.test_guard import ANA, BO, flow, ready  # noqa: F401
from tests.test_scouts import PARTNER

DETAILS = {"industry": "Stolen", "size": "11-50", "country": "Stolen", "name": "Stolen", "job_title": "Stolen", "person_id": "x"}
BODIES = {
    "PATCH /api/workspaces/{workspace_id}/members/{user_id}": {"role": "viewer"},
    "POST /api/workspaces/{workspace_id}/invitations": {"email": "eve@beta.example", "role": "owner"},
    "POST /api/workspaces/{workspace_id}/keys": {"name": "Stolen", "role": "member"},
    "PUT /api/workspaces/{workspace_id}/company": DETAILS,
    "POST /api/workspaces/{workspace_id}/company/close": {"company": "Acme"},
    "PUT /api/workspaces/{workspace_id}/retention": {"keep_days": 30},
    "PUT /api/workspaces/{workspace_id}/sso": {"issuer": "https://id.beta.example", "client_id": "x", "client_secret": "y", "role": "member"},
    "PATCH /api/workspaces/{workspace_id}/sso": {"required": False},
    "POST /api/workspaces/{workspace_id}/domains": {"domain": "stolen.example"},
    "PATCH /api/workspaces/{workspace_id}": {"name": "Stolen"},
    "PUT /api/workspaces/{workspace_id}/budget": {"live_limit": 0},
    "PUT /api/workspaces/{workspace_id}/integrations": {"webhook_url": ""},
    "POST /api/scouts/{scout_id}/check": PARTNER,
    "PUT /api/scouts/{scout_id}": PARTNER,
    "PATCH /api/scouts/{scout_id}": {"enabled": False},
    "PUT /api/campaigns/{campaign_id}/agents": {"agents": []},
    "PUT /api/accounts/{account_id}/signals/{signal_id}/verdict": {"verdict": "wrong"},
    "POST /api/accounts/{account_id}/contacts/find": {},
    "POST /api/contacts/{contact_id}/choose": {"chosen": True},
    "PUT /api/sellers/{profile_id}": {
        "name": "Stolen", "description": "Stolen", "discovery_topics": "Stolen", "competitor_hint": "Stolen", "products": [{
            "id": "x", "name": "Stolen", "description": "Stolen", "problem": "Stolen", "value": "Stolen", "question": "Stolen", "disqualifier": "Stolen",
            "categories": ["api_expansion"], "personas": [{"role": "x", "responsibilities": "x", "priorities": "x", "concerns": "x", "angle": "x"}]}]},
    "POST /api/campaigns/{campaign_id}/import": {"companies": ["stolen.example"]},
    "PUT /api/campaigns/{campaign_id}/watch": {"interval_hours": 168},
    "PATCH /api/drafts/{draft_id}": {"body": "Stolen"},
    "POST /api/drafts/{draft_id}/feedback": {"body": "Stolen", "change": True},
    "POST /api/drafts/{draft_id}/approve": {},
    "PUT /api/drafts/{draft_id}/outcome": {"kind": "declined", "version": 1},
}

QUERIES = {"GET /api/workspaces/{workspace_id}/retention": {"days": 30}}


def routes():
    from signalops.main import app

    return sorted((method, route.path) for route in app.routes if isinstance(route, APIRoute) and route.path.startswith("/api/")
                  for method in route.methods if not route.path.startswith("/api/operator/"))


@pytest.fixture
def acme(service, flow):  # noqa: F811
    """Ana's company with something in every part of it, and the id of each."""
    ana = ready()
    space = ana.get("/api/workspaces").json()[0]["id"]
    scout = ana.post("/api/scouts", json=PARTNER).json()["id"]
    campaign = flow.store.create_campaign(CampaignInput(name="Acme secret", mode="demo", account_limit=2, seller_profile=ana.get("/api/settings").json()["sellers"][0]["id"]), workspace_id=space)
    run = flow.enqueue(campaign.id)
    flow.execute(run.id)
    account = next(item for item in (ana.get(f"/api/accounts/{row['id']}").json() for row in ana.get("/api/accounts").json()) if item["signals"] and item["drafts"])
    draft = account["drafts"][0]["id"]
    assert ana.post(f"/api/drafts/{draft}/approve", params={"accept_unsourced": True}).status_code == 200
    assert ana.put(f"/api/drafts/{draft}/outcome", json={"kind": "meeting", "version": 1}).status_code == 200
    contact = ana.post(f"/api/accounts/{account['id']}/contacts/find", json={}).json()["contacts"][0]["id"]
    ids = {
        "workspace_id": space, "user_id": ana.get("/api/session").json()["user"]["id"], "scout_id": scout, "key": scout, "campaign_id": campaign.id,
        "run_id": run.id, "account_id": account["id"], "signal_id": account["signals"][0]["id"], "draft_id": draft, "contact_id": contact,
        "evidence_id": account["evidence"][0]["id"], "profile_id": ana.get("/api/settings").json()["sellers"][0]["id"],
        "feedback_id": ana.post(f"/api/drafts/{draft}/feedback", json={"body": "Secret remark", "change": True}).json()["id"],
        "invitation_id": invite(ana, "new@acme.example", workspace=space).json()["id"],
        "domain": ana.post(f"/api/workspaces/{space}/domains", json={"domain": "proof.acme.example"}).json()["pending"][0]["domain"],
        "key_id": ana.post(f"/api/workspaces/{space}/keys", json={"name": "K", "role": "member"}).json()["id"],
    }
    assert ana.put(f"/api/campaigns/{campaign.id}/watch", json={"interval_hours": 168}).status_code in (200, 201)
    return ana, ids


def everything(client, space):
    found = client.get(f"/api/workspaces/{space}/download").json()
    return {key: value for key, value in found.items() if key not in ("exported_at", "audit")}


def filled(path, ids):
    return re.sub(r"{(\w+)}", lambda match: ids[match[1]], path)  # A new kind of id fails here: add it above.


def test_no_route_gives_or_changes_another_companys_records(acme):
    ana, ids = acme
    bo = ready(BO, "Beta", "beta.example")
    before, tried, wrong = everything(ana, ids["workspace_id"]), 0, []
    for method, path in routes():
        if "{" not in path:
            continue
        name = f"{method} {path}"
        answer = bo.request(method, filled(path, ids), json=BODIES.get(name), params=QUERIES.get(name))
        if answer.status_code != 404 or "ecret" in answer.text or "Acme" in answer.text:
            wrong.append((name, answer.status_code, answer.text[:300]))
        tried += 1
    assert wrong == [] and tried >= 50
    assert everything(ana, ids["workspace_id"]) == before


def test_the_same_requests_reach_the_owners_own_records(acme):
    """Otherwise the test above could pass on ids that do not exist."""
    ana, ids = acme
    for method, path in routes():
        if "{" in path and method == "GET":
            assert ana.get(filled(path, ids), params=QUERIES.get(f"GET {path}")).status_code == 200, path


def test_no_list_shows_another_companys_records(acme):
    ana, ids = acme
    bo = ready(BO, "Beta", "beta.example")
    known = [value for name, value in ids.items() if name not in ("signal_id", "evidence_id")] + ["Acme secret", "Secret remark", ANA]
    for method, path in routes():
        if method != "GET" or "{" in path or "/auth/" in path:
            continue
        plain = bo.get(path)
        assert plain.status_code < 500 and not [item for item in known if item in plain.text], path
        named = bo.get(path, headers={"X-SignalOps-Workspace": ids["workspace_id"]})  # Naming the workspace does not open it.
        assert not [item for item in known if item in named.text], path
        filtered = bo.get(path, params={"campaign_id": ids["campaign_id"], "account_id": ids["account_id"], "workspace": ids["workspace_id"]})
        assert not [item for item in known if item in filtered.text], path
