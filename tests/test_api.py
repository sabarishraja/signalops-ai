from urllib.parse import urlencode

import pytest


def checked(response):
    assert response.is_success, response.text
    return response.json()


def campaign_run(client, **overrides):
    payload = {
        "name": "Test campaign",
        "industry": "",
        "geography": "",
        "company_size": "",
        "product_focus": "",
        "mode": "demo",
        "account_limit": 6,
        **overrides,
    }
    campaign = checked(client.post("/api/campaigns", json=payload))
    checked(client.post(f"/api/campaigns/{campaign['id']}/run"))
    return campaign["id"]


def accounts(client, campaign_id):
    return checked(client.get("/api/accounts?" + urlencode({"campaign_id": campaign_id})))


def detail(client, account_id):
    return checked(client.get(f"/api/accounts/{account_id}"))


def test_health_and_schema(client):
    assert client.get("/api/health").is_success
    assert "/api/drafts/{draft_id}/approve" in checked(client.get("/openapi.json"))["paths"]


def test_demo_provenance_validation_and_scoring(client):
    rows = accounts(client, campaign_run(client))
    assert len(rows) == 6
    assert len({row["domain"] for row in rows}) == 6
    assert len({row["industry"] for row in rows}) == 6
    strongest = detail(client, max(rows, key=lambda row: row["score"])["id"])
    assert strongest["mode"] == "demo"
    assert strongest["evidence"]
    assert strongest["signals"]
    evidence_ids = {item["id"] for item in strongest["evidence"]}
    signal_ids = {signal["id"] for signal in strongest["signals"]}
    for signal in strongest["signals"]:
        assert signal["evidence_ids"]
        assert set(signal["evidence_ids"]) <= evidence_ids
    for item in strongest["recommendations"]:
        assert item["signal_ids"]
        assert set(item["signal_ids"]) <= signal_ids
    assert sum(part["points"] for part in strongest["score_breakdown"]) == strongest["score"]
    assert sum(part["max"] for part in strongest["score_breakdown"]) == 100
    assert strongest["score"] > min(item["score"] for item in rows)


def test_edit_approval_block_and_approved_export(client):
    rows = accounts(client, campaign_run(client))
    account = detail(client, max(rows, key=lambda row: row["score"])["id"])
    draft = next(item for item in account["drafts"] if item["channel"] == "email")
    path = f"/api/drafts/{draft['id']}"
    checked(client.patch(path, json={"body": draft["body"] + "\nContact fake@invalid.example for a 99% guarantee."}))
    assert client.post(path + "/approve").status_code == 409
    checked(client.patch(path, json={"body": draft["body"] + "\nThanks for considering."}))
    approved = checked(client.post(path + "/approve"))
    assert approved["status"].lower() == "approved"
    response = client.get("/api/export?approved_only=true&format=csv")
    assert response.is_success
    assert "Thanks for considering." in response.text
    assert "99% guarantee" not in response.text
    checked(client.patch(path, json={"body": draft["body"]}))
    assert "Thanks for considering." not in client.get("/api/export?approved_only=true&format=csv").text


def test_run_history_and_deduplication(client):
    campaign_id = campaign_run(client, companies=["example.com", "https://www.example.com/about"])
    rows = accounts(client, campaign_id)
    assert len(rows) == 1
    assert rows[0]["domain"] == "example.com"
    matching = [run for run in checked(client.get("/api/runs")) if run["campaign_id"] == campaign_id]
    assert matching and matching[0]["finished_at"]
    assert len(matching[0]["steps"]) >= 8
    assert any(step["attempts"] >= 1 for step in matching[0]["steps"])
    checked(client.post(f"/api/campaigns/{campaign_id}/run"))
    assert len(accounts(client, campaign_id)) == 1

def test_unknown_import_has_no_supporting_claims(client):
    rows = accounts(client, campaign_run(client, companies=["Midsummer Test Company"]))
    assert len(rows) == 1
    account = detail(client, rows[0]["id"])
    assert account["evidence"] == []
    assert account["signals"] == []
    assert account["recommendations"] == []
    assert account["score"] < 25
    if account["drafts"]:
        assert all(draft["review"]["status"] == "needs_review" for draft in account["drafts"])

def test_partial_failure_retries_only_incomplete_stages(client, monkeypatch):
    from signalops.models import Evidence
    from signalops.providers import LiveResearch, ProviderError

    fail_once = {"platform.example"}
    requests = []

    def simulated_research(self, account):
        requests.append(account.domain)
        if account.domain in fail_once:
            fail_once.remove(account.domain)
            raise ProviderError("Test provider temporarily unavailable.")
        return [Evidence(
            id=account.id + "-source", title="Engineering update",
            url=f"https://{account.domain}/news",
            excerpt="The company announced a new AI product.",
            retrieved_at="2026-12-07", source_type="Public webpage", origin="Test provider",
        )], []

    monkeypatch.setattr(LiveResearch, "research", simulated_research)
    campaign_id = campaign_run(
        client, mode="live", companies=["platform.example", "models.example"]
    )
    rows = accounts(client, campaign_id)
    failed = next(row for row in rows if row["domain"] == "platform.example")
    runs = checked(client.get("/api/runs"))
    run = next(row for row in runs if row["campaign_id"] == campaign_id)
    assert run["status"] == "partial"
    assert any(step["account_id"] == failed["id"] and step["error"] for step in run["steps"])

    checked(client.post(f"/api/runs/{run['id']}/retry"))
    result = next(row for row in checked(client.get("/api/runs")) if row["id"] == run["id"])
    assert result["status"] == "completed"
    assert requests.count("models.example") == 1
    assert requests.count("platform.example") == 2
    assert any(step["account_id"] == failed["id"] and step["attempts"] == 2 for step in result["steps"])
    assert len(accounts(client, campaign_id)) == 2


def test_demo_reset_preserves_user_campaigns(client):
    alternate = campaign_run(client, companies=["Aster Relay"])
    old_sample = next(item for item in checked(client.get("/api/campaigns")) if item["is_sample"])
    reset = checked(client.post("/api/demo/reset"))
    assert reset["campaign_id"] != old_sample["id"]
    assert client.get(f"/api/campaigns/{old_sample['id']}").status_code == 404
    assert len(accounts(client, alternate)) == 1
    assert len(accounts(client, reset["campaign_id"])) == 6


def test_rejects_cross_origin_browser_writes(client):
    response = client.post("/api/demo/reset", headers={"Origin": "https://other.example"})
    assert response.status_code == 403


@pytest.mark.parametrize("companies", [[], ["Name without a domain"]])
def test_live_campaign_requires_discovery_input_without_search(client, companies):
    response = client.post("/api/campaigns", json={
        "name": "Unconfigured live campaign", "mode": "live", "companies": companies,
    })
    assert response.status_code == 422
    assert "company domain or public research URL" in response.json()["detail"]
    assert all(item["name"] != "Unconfigured live campaign" for item in checked(client.get("/api/campaigns")))


def test_existing_failed_discovery_can_add_sources_and_retry(client, monkeypatch):
    from signalops.main import app
    from signalops.models import CampaignInput, Run, Step, now
    from signalops.providers import LiveResearch
    from signalops.store import identifier
    from signalops.workflow import DISCOVERY

    workflow = app.state.workflow
    stamp = now()
    campaign = workflow.store.create_campaign(CampaignInput(name="Existing live campaign", mode="live"))
    run = Run(id="previous-run", campaign_id=campaign.id, status="failed", started_at=stamp, finished_at=stamp)
    step = Step(
        id=identifier(run.id, DISCOVERY, "campaign"), name=DISCOVERY,
        account_id=None, status="failed", started_at=stamp, finished_at=stamp,
    )
    with workflow.store.connect(write=True) as connection:
        workflow.store.write_run(connection, run)
        workflow.store.write_step(connection, run.id, step)

    assert client.post(f"/api/runs/{run.id}/retry").status_code == 422
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], []))
    imported = checked(client.post(f"/api/campaigns/{campaign.id}/import", json={
        "urls": ["https://company.example/news"],
    }))
    assert imported[0]["domain"] == "company.example"
    checked(client.post(f"/api/runs/{run.id}/retry"))
    repaired = checked(client.get(f"/api/runs/{run.id}"))
    assert repaired["status"] == "completed"
    assert next(item for item in repaired["steps"] if item["name"] == DISCOVERY)["attempts"] == 2
