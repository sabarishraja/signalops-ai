"""Agents a company makes: what they find, what they cost, who may see them, and what people say about their work."""

import json

import pytest

from signalops import agents, crew, providers, scouts
from signalops.models import Account, Campaign, CampaignInput, Evidence, Finding, Scout, ScoutInput, Verdict
from signalops.workflow import Workflow
from tests.people import OWNER, join, register, sign_in
from tests.test_agents import PRODUCTS, fixture_account

PARTNER = {
    "name": "Partner news", "looks_for": "The company announced a partnership.", "phrases": ["partner* with", "strategic partnership"],
    "points": 6, "topic": "new partner program", "why_it_matters": "Partners bring integration work.",
}


def scout(**changes):
    return Scout(**{**PARTNER, "id": "scout-1", "created_at": "2026-12-01", "updated_at": "2026-12-01", **changes})


def source(excerpt, key="e1", kind="Public webpage", published="2026-12-01"):
    return Evidence(id=key, title="Page", url=f"https://acme.example/{key}", excerpt=excerpt, retrieved_at="2026-12-05",
                    source_type=kind, published_at=published, origin="Fetched public page")


def account_with(*evidence, mode="live"):
    return Account(id="a1", campaign_id="c1", name="Acme", domain="acme.example", industry="Software", description="", mode=mode,
                   created_at="x", updated_at="x", geography="Unknown", size="Unknown", discovery_reason="", origin="", urls=[],
                   evidence=list(evidence))


def found_by(account, *team, **options):
    for item in team:
        account.findings += scouts.look(item, account.evidence, options.get("model"))[0]
    return agents.detect_signals(account, None, team, options.get("verdicts", ()))


class Model:
    base_url, api_key, model = "https://provider.example", "key", "model"


def answer(monkeypatch, *quotes):
    calls = []

    def post(url, key, payload, service, timeout=0):
        calls.append(payload)
        return {"choices": [{"message": {"content": json.dumps({"quotes": list(quotes)})}}]}
    monkeypatch.setattr(providers, "_provider_post", post)
    return calls


# ---- What a scout finds ----------------------------------------------------------------------------

def test_phrases_find_a_sentence_that_stands_in_the_source():
    text = "Welcome. Acme is partnering   with Globex on payments! More soon."
    [signal] = found_by(account_with(source(text)), scout())
    assert signal.category == "Partner news" and signal.points == 6 and signal.agent_id == "scout-1"
    assert signal.grounds[0].quote == "Acme is partnering   with Globex on payments" and signal.grounds[0].quote in text
    assert signal.grounds[0].found_by == "agent"


@pytest.mark.parametrize("text", [
    "Acme may consider a strategic partnership.",
    "Acme plans to announce a strategic partnership.",
    "Acme could sign a strategic partnership next year.",
    "The strategic partnership with Globex is on hold.",
])
def test_plans_and_stopped_work_do_not_count(text):
    assert found_by(account_with(source(text)), scout()) == []


def test_the_month_of_may_is_not_a_hedge():
    assert len(found_by(account_with(source("In May Acme signed a strategic partnership.")), scout())) == 1


@pytest.mark.parametrize("text", ["The strategicpartnership page.", "Our strategic-partnerships team."])
def test_phrases_match_whole_words_only(text):
    assert found_by(account_with(source(text)), scout(phrases=["strategic partnership"])) == []


def test_a_phrase_is_text_and_never_a_pattern():
    assert found_by(account_with(source("Acme ships things")), scout(phrases=["a.*s", "(((", "[a-z]+"])) == []


def test_a_scout_reads_only_the_kinds_of_source_it_was_given():
    account = account_with(source("Acme signed a strategic partnership.", kind="News coverage"))
    assert found_by(account, scout(sources=["company"])) == []
    assert len(found_by(account, scout(sources=["news"]))) == 1


def test_model_quotes_must_stand_in_the_source_and_not_be_hedged(monkeypatch):
    calls = answer(monkeypatch, {"source": "S1", "quote": "Acme and Globex joined forces on payments"},
                   {"source": "S1", "quote": "Acme bought Globex for a billion"}, {"source": "S9", "quote": "Acme and Globex joined"},
                   {"source": "S2", "quote": "Acme could join Initech on search"}, "nonsense")
    account = account_with(source("Acme and Globex joined forces on payments."), source("Acme could join Initech on search.", "e2"))
    findings, problem = scouts.look(scout(), account.evidence, Model())
    assert [(item.evidence_id, item.quote, item.found_by) for item in findings] == [
        ("e1", "Acme and Globex joined forces on payments", "model")]
    assert problem == "" and len(calls) == 1


def test_a_model_failure_leaves_the_phrases(monkeypatch):
    def broken(*args, **kwargs):
        raise providers.ProviderError("Model provider could not be reached.")
    monkeypatch.setattr(providers, "_provider_post", broken)
    findings, problem = scouts.look(scout(), [source("Acme signed a strategic partnership.")], Model())
    assert len(findings) == 1 and "could not be reached" in problem


def test_no_model_call_when_there_is_nothing_to_read(monkeypatch):
    calls = answer(monkeypatch)
    assert scouts.look(scout(sources=["jobs"]), [source("Acme signed a strategic partnership.")], Model()) == ([], "")
    assert calls == []


def test_a_finding_that_no_longer_matches_its_source_is_dropped():
    account = account_with(source("Something else."))
    account.findings = [Finding(agent_id="scout-1", version=1, evidence_id="e1", quote="Acme partnered", found_by="phrase")]
    assert agents.detect_signals(account, None, [scout()]) == []


# ---- What its signal does --------------------------------------------------------------------------

def test_a_scouts_signal_scores_matches_a_product_and_reaches_the_drafts():
    account = account_with(source("Acme signed a strategic partnership with Globex."))
    campaign = Campaign(id="c1", created_at="x", name="C")
    account.signals = found_by(account, scout())
    account.recommendations = agents.match_products(account, campaign, PRODUCTS)
    account.personas = agents.recommend_personas(account, PRODUCTS)
    assert account.recommendations and account.personas
    assert {part.label: part.points for part in agents.score_account(account, campaign)}["Buying-signal strength"] == 6
    drafts, _ = crew.run_crew(account, crew.TemplateWriter(), crew.RuleChecker())
    email = next(item for item in drafts if item.channel == "email")
    assert "your new partner program" in email.body and email.review.status == "pass"
    assert any(line.kind == "evidence" and line.evidence_id == "e1" for line in email.review.lines)


def test_built_in_signals_show_their_grounds_without_changing():
    account, _ = fixture_account()
    assert [signal.grounds[0].found_by for signal in account.signals] == ["sample label"] * len(account.signals)
    live = account_with(source("Intro here. Acme announced the launch of AI agents for support. Bye."))
    [signal] = agents.detect_signals(live)
    assert signal.grounds[0].quote == "Acme announced the launch of AI agents for support" and signal.grounds[0].found_by == "rule"
    assert signal.points == agents.RULES["ai_launch"].points


def test_near_misses_say_why_a_sentence_was_turned_down():
    account = account_with(source("Acme could announce a launch of AI agents."), source("Acme launched AI agents. It might launch AI models.", "e2"))
    [miss] = agents.near_misses(account)
    assert miss.evidence_id == "e1" and "could" in miss.reason and miss.quote in account.evidence[0].excerpt


def test_a_wrong_mark_leaves_a_signal_out_until_a_new_source_appears():
    account = account_with(source("Acme signed a strategic partnership."))
    [signal] = found_by(account, scout())
    wrong = Verdict(account_id="a1", signal_id=signal.id, agent_id="scout-1", verdict="wrong", evidence_ids=["e1"], rejected=["e1"], at="x")
    assert agents.detect_signals(account, None, [scout()], [wrong]) == []
    account.evidence.append(source("Acme is partnering with Initech.", "e2"))
    account.findings = []
    [again] = found_by(account, scout(), verdicts=[wrong])
    assert again.evidence_ids == ["e2"]


# ---- Through the app -------------------------------------------------------------------------------

def make(client, **changes):
    return client.post("/api/scouts", json={**PARTNER, **changes})


def demo_scout(client):
    """One that finds something in the sample companies."""
    made = make(client, name="Routing work", looks_for="Work on routing model requests.", phrases=["routing model requests"], topic="model routing work")
    assert made.status_code == 201, made.text
    return made.json()


def run_with(client, *ids, name="Mine"):
    campaign = client.post("/api/campaigns", json={"name": name, "mode": "demo", "agents": list(ids)}).json()
    assert client.post(f"/api/campaigns/{campaign['id']}/run").status_code == 202
    return campaign


def test_a_scout_runs_in_a_campaign_and_its_work_can_be_seen(client):
    made = demo_scout(client)
    campaign = run_with(client, made["id"])
    run = client.get("/api/runs", params={"campaign_id": campaign["id"]}).json()[0]
    assert run["status"] == "completed"
    turns = [step for step in run["steps"] if step["agent_id"] == made["id"]]
    assert len(turns) == 6 and {step["name"] for step in turns} == {"Routing work"}
    aster = next(item for item in client.get("/api/accounts", params={"campaign_id": campaign["id"]}).json() if item["name"] == "Aster Relay")
    signals = client.get(f"/api/accounts/{aster['id']}").json()["signals"]
    assert any(item["agent_id"] == made["id"] for item in signals)
    seen = client.get(f"/api/agents/{made['id']}").json()
    assert seen["stats"]["turns"] == 6 and seen["stats"]["found"] == 1 and seen["campaigns"] == ["Mine"]
    assert seen["turns"][0]["account"] and any("routing model requests" in line["detail"] for turn in seen["turns"] for line in turn["trace"])


def test_a_paused_scout_does_not_run_and_a_deleted_one_leaves_its_campaigns(client):
    made = demo_scout(client)
    campaign = client.post("/api/campaigns", json={"name": "Mine", "mode": "demo", "agents": [made["id"]]}).json()
    assert client.patch(f"/api/scouts/{made['id']}", json={"enabled": False}).json()["enabled"] is False
    client.post(f"/api/campaigns/{campaign['id']}/run")
    assert not any(step["agent_id"] for step in client.get("/api/runs", params={"campaign_id": campaign["id"]}).json()[0]["steps"])
    assert client.delete(f"/api/scouts/{made['id']}").status_code == 204
    assert client.get(f"/api/campaigns/{campaign['id']}").json()["agents"] == []


def test_editing_raises_the_version_only_when_something_changed(client):
    made = make(client).json()
    assert client.put(f"/api/scouts/{made['id']}", json=PARTNER).json()["version"] == 1
    assert client.put(f"/api/scouts/{made['id']}", json={**PARTNER, "points": 9}).json()["version"] == 2


@pytest.mark.parametrize("change", [
    {"name": "Funding round"}, {"topic": "platform"}, {"topic": "a b"}, {"phrases": ["..."]}, {"phrases": []}, {"phrases": ["ok word"] * 11},
    {"points": 11}, {"sources": []}, {"sources": ["linkedin"]}, {"name": "x"},
])
def test_a_scout_that_would_mislead_is_refused(client, change):
    assert make(client, **change).status_code == 422


def test_names_are_unique_and_the_number_is_limited(client, monkeypatch):
    assert make(client).status_code == 201
    assert make(client, name="PARTNER NEWS").status_code == 422
    monkeypatch.setattr(scouts, "MAX_SCOUTS", 1)
    assert make(client, name="Another one").status_code == 409


def test_trying_a_scout_reads_stored_pages_and_saves_nothing(client, monkeypatch):
    monkeypatch.setattr(providers, "_provider_post", lambda *a, **k: pytest.fail("A trial must not call a provider."))
    trial = client.post("/api/scouts/try", json={**PARTNER, "phrases": ["routing model requests"]}).json()
    assert trial["accounts"] == 6 and [item["account"] for item in trial["matches"]] == ["Aster Relay"]
    assert [item["key"] for item in client.get("/api/agents").json() if item["scout"]] == []


def test_a_trial_counts_a_company_in_two_campaigns_once(client):
    run_with(client, demo_scout(client)["id"])
    trial = client.post("/api/scouts/try", json={**PARTNER, "phrases": ["routing model requests"]}).json()
    assert trial["accounts"] == 6 and [item["account"] for item in trial["matches"]] == ["Aster Relay"]


def test_marks_are_counted_for_the_agent_that_found_the_signal(client):
    made = demo_scout(client)
    campaign = run_with(client, made["id"])
    aster = next(item for item in client.get("/api/accounts", params={"campaign_id": campaign["id"]}).json() if item["name"] == "Aster Relay")
    signals = client.get(f"/api/accounts/{aster['id']}").json()["signals"]
    mine = next(item for item in signals if item["agent_id"])
    built_in = next(item for item in signals if not item["agent_id"])
    url = f"/api/accounts/{aster['id']}/signals/"
    assert client.put(url + mine["id"] + "/verdict", json={"verdict": "wrong"}).status_code == 200
    client.put(url + built_in["id"] + "/verdict", json={"verdict": "right"})
    stats = {item["key"]: item["stats"] for item in client.get("/api/agents").json()}
    assert (stats[made["id"]]["right"], stats[made["id"]]["wrong"]) == (0, 1)
    assert (stats["signals"]["right"], stats["signals"]["wrong"]) == (1, 0)
    client.post(f"/api/campaigns/{campaign['id']}/run")
    after = client.get(f"/api/accounts/{aster['id']}").json()["signals"]
    assert {item["signal"] for item in client.get(f"/api/accounts/{aster['id']}/verdicts").json()} == {mine["category"], built_in["category"]}
    assert mine["id"] not in {item["id"] for item in after} and built_in["id"] in {item["id"] for item in after}
    # Taking the mark back works although the signal is gone, and the next run finds it again.
    assert client.put(url + mine["id"] + "/verdict", json={"verdict": None}).status_code == 200
    client.post(f"/api/campaigns/{campaign['id']}/run")
    assert mine["id"] in {item["id"] for item in client.get(f"/api/accounts/{aster['id']}").json()["signals"]}
    assert client.put(url + "nothing/verdict", json={"verdict": "wrong"}).status_code == 404


def test_the_writer_reports_what_people_approved(client):
    draft = client.get("/api/review").json()[0]["drafts"][0]
    assert client.post(f"/api/drafts/{draft['id']}/approve").status_code == 200
    writer = next(item for item in client.get("/api/agents").json() if item["key"] == "writer")
    assert (writer["stats"]["approved"], writer["stats"]["unedited"]) == (1, 1)


def test_every_stage_that_does_work_has_an_agent_on_the_page():
    from signalops import roster, workflow
    assert {item.stage for item in roster.BUILT_IN} == {workflow.DISCOVERY, *workflow.STAGES} - {workflow.HUMAN}


def test_a_scouts_model_calls_are_counted_on_its_step(client, monkeypatch):
    workflow: Workflow = client.app.state.workflow
    workflow.model = providers.OpenAIClassifier("https://provider.example", "key", "model")

    class Research:
        def research(self, account, team=()):
            return [source("Acme signed a strategic partnership.")], []
    monkeypatch.setattr(workflow, "provider", lambda campaign: Research())
    monkeypatch.setattr(providers, "_post_once_more", lambda *a, **k: {
        "choices": [{"message": {"content": '{"quotes": []}'}}], "usage": {"total_tokens": 321}})
    made = make(client).json()
    campaign = workflow.store.create_campaign(CampaignInput(name="Live", mode="live", agents=[made["id"]]))
    account = account_with().model_copy(update={"campaign_id": campaign.id})
    with workflow.store.connect(write=True) as connection:
        workflow.store.write_account(connection, account)
        from signalops.models import Run
        workflow.store.write_run(connection, Run(id="r1", campaign_id=campaign.id, status="running", started_at="2026-12-25"))
    assert workflow.run_stage("r1", campaign, "Company Research", "a1")
    assert workflow.run_stage("r1", campaign, "scout:" + made["id"], "a1", Scout(**made))
    step = workflow.store.run("r1").steps[-1]
    assert step.outputs == {"found": 1, "model_calls": 1, "tokens": 321}


# ---- Who may see and change them -------------------------------------------------------------------

def test_scouts_stay_in_their_workspace(client):
    other = client.post("/api/workspaces", json={"name": "Other"}).json()["id"]
    made = make(client).json()
    there = {"X-SignalOps-Workspace": other}
    assert [item for item in client.get("/api/agents", headers=there).json() if item["scout"]] == []
    assert client.get(f"/api/agents/{made['id']}", headers=there).status_code == 404
    for method, path, body in (("PUT", "", PARTNER), ("PATCH", "", {"enabled": False}), ("DELETE", "", None)):
        assert client.request(method, f"/api/scouts/{made['id']}{path}", headers=there, json=body).status_code == 404
    assert client.post("/api/campaigns", headers=there, json={"name": "C", "mode": "demo", "agents": [made["id"]]}).status_code == 422
    assert client.delete(f"/api/workspaces/{other}").status_code == 204


def test_numbers_come_from_the_callers_workspace_only(client):
    other = client.post("/api/workspaces", json={"name": "Other"}).json()["id"]
    assert client.get("/api/agents").json()[0]["stats"]["turns"] == 1  # The sample's run.
    assert all(item["stats"]["turns"] == 0 for item in client.get("/api/agents", headers={"X-SignalOps-Workspace": other}).json())


def test_another_company_sees_nothing_of_it(service):
    first, second = register("ana@acme.example"), register("bo@globex.example", "Globex", "globex.example")
    made = make(first).json()
    assert second.get(f"/api/agents/{made['id']}").status_code == 404
    assert [item for item in second.get("/api/agents").json() if item["scout"]] == []


def test_a_viewer_sees_agents_and_changes_nothing(team):
    owner = sign_in(OWNER)
    made = make(owner).json()
    viewer = join(owner, "client@brand.example", "viewer")
    assert viewer.get(f"/api/agents/{made['id']}").status_code == 200
    account = viewer.get("/api/accounts").json()[0]
    signal = viewer.get(f"/api/accounts/{account['id']}").json()["signals"][0]
    for method, path, body in (
        ("POST", "/api/scouts", PARTNER), ("POST", "/api/scouts/try", PARTNER), ("DELETE", f"/api/scouts/{made['id']}", None),
        ("PUT", f"/api/campaigns/{account['campaign_id']}/agents", {"agents": []}),
        ("PUT", f"/api/accounts/{account['id']}/signals/{signal['id']}/verdict", {"verdict": "wrong"}),
    ):
        assert viewer.request(method, path, json=body).status_code == 403, path


def test_demo_visitors_make_their_own_but_leave_the_sample_alone(make_client):
    http, app = make_client(public_mode=True)
    with http as visitor:
        ana, bo = {"X-Forwarded-For": "203.0.113.5"}, {"X-Forwarded-For": "203.0.113.9"}
        made = visitor.post("/api/scouts", json=PARTNER, headers=ana)
        assert made.status_code == 201
        assert visitor.get(f"/api/agents/{made.json()['id']}", headers=bo).status_code == 404
        sample = visitor.get("/api/accounts", headers=ana).json()[0]
        signal = visitor.get(f"/api/accounts/{sample['id']}", headers=ana).json()["signals"][0]
        assert visitor.put(f"/api/accounts/{sample['id']}/signals/{signal['id']}/verdict", json={"verdict": "wrong"}, headers=ana).status_code == 403
        assert visitor.put(f"/api/campaigns/{sample['campaign_id']}/agents", json={"agents": []}, headers=ana).status_code == 403
        with app.state.workflow.store.connect(write=True) as connection:
            app.state.workflow.store.delete_visitor_data(connection, "2999-01-01", "2000-01-01")
        assert [item for item in visitor.get("/api/agents", headers=ana).json() if item["scout"]] == []


def test_deleting_a_workspace_deletes_its_scouts(client):
    other = client.post("/api/workspaces", json={"name": "Other"}).json()["id"]
    client.post("/api/scouts", json=PARTNER, headers={"X-SignalOps-Workspace": other})
    client.delete(f"/api/workspaces/{other}")
    assert client.app.state.workflow.store.scouts(other) == []


def test_templates_are_valid_scouts():
    for item in scouts.TEMPLATES:
        scouts.check(ScoutInput(**item.model_dump()), [])


def test_a_scout_cannot_be_given_a_search_it_would_waste(client):
    answer = client.post("/api/scouts", json=scouts.TEMPLATES[0].model_dump() | {"search": True, "sources": ["company"]})
    assert answer.status_code == 422 and "News" in answer.json()["detail"]


def test_where_the_agents_looked_is_kept_when_research_fails(client, monkeypatch):
    from signalops.main import app
    from signalops.models import SourceVisit

    campaign = client.post("/api/campaigns", json={"name": "Failing", "mode": "demo", "account_limit": 1}).json()

    def fail(account, asked=()):
        account.visits = [SourceVisit(kind="company", url="https://acme.example/", outcome="refused", detail="Not allowed.")]
        raise providers.ProviderError("Nothing could be read.")

    monkeypatch.setattr(app.state.workflow.demo, "research", fail)
    client.post(f"/api/campaigns/{campaign['id']}/run")
    found = [item for item in client.get("/api/accounts").json() if item["campaign_id"] == campaign["id"]]
    assert client.get(f"/api/accounts/{found[0]['id']}").json()["visits"][0]["outcome"] == "refused"


def test_a_model_cannot_quote_around_a_hedge(monkeypatch):
    answer(monkeypatch, {"source": "S1", "quote": "launch a new partner program"})
    hedged = account_with(source("Welcome. We may launch a new partner program next year."))
    assert scouts.look(scout(), hedged.evidence, Model())[0] == []
    answer(monkeypatch, {"source": "S1", "quote": "launch a new partner program"})
    stated = account_with(source("We might hire. This week we launch a new partner program."))
    assert len(scouts.look(scout(), stated.evidence, Model())[0]) == 1


def test_a_source_judged_wrong_stays_out_when_the_signal_is_later_marked_right(client):
    from signalops.main import app

    store = app.state.workflow.store
    account = next(item for item in map(store.account, [row.id for row in store.accounts()]) if item.signals)
    signal = account.signals[0]
    url = f"/api/accounts/{account.id}/signals/{signal.id}/verdict"
    old = signal.evidence_ids
    client.put(url, json={"verdict": "wrong"})
    signal.evidence_ids = ["a-new-source"]
    with store.connect(write=True) as connection:
        store.write_account(connection, account)
    [mark] = client.put(url, json={"verdict": "right"}).json()
    assert mark["verdict"] == "right" and mark["rejected"] == sorted(old)
    assert client.put(url, json={"verdict": None}).json() == []


def test_a_claim_judged_wrong_leaves_the_approved_drafts(client):
    """Harbor Ledger's handoff names a compliance program that no product uses, so the product match does not change."""
    account = next(item for item in client.get("/api/accounts").json() if item["name"] == "Harbor Ledger")
    client.post(f"/api/campaigns/{account['campaign_id']}/run")  # The compliance source appears on the second check.
    detail = client.get(f"/api/accounts/{account['id']}").json()
    for draft in detail["drafts"]:
        assert client.post(f"/api/drafts/{draft['id']}/approve", params={"accept_unsourced": True}).status_code == 200
    signal = next(item for item in detail["signals"] if item["category"] == "Compliance program")
    assert "compliance" in next(item["body"] for item in detail["drafts"] if item["channel"] == "handoff")
    client.put(f"/api/accounts/{account['id']}/signals/{signal['id']}/verdict", json={"verdict": "wrong"})
    client.post(f"/api/campaigns/{account['campaign_id']}/run")
    after = client.get(f"/api/accounts/{account['id']}").json()
    handoff = next(item for item in after["drafts"] if item["channel"] == "handoff")
    assert handoff["status"] == "pending" and "compliance" not in handoff["body"]


def test_an_approval_ends_when_a_line_loses_its_source(client):
    from signalops.main import app
    from signalops.workflow import QUALITY

    flow = app.state.workflow
    summary = next(item for item in flow.store.accounts() if item.name == "Harbor Ledger")
    client.post(f"/api/campaigns/{summary.campaign_id}/run")  # The compliance source appears on the second check.
    account = flow.store.account(summary.id)
    for draft in account.drafts:
        draft.status, draft.approved_at = "approved", "2026-12-20"
    account.signals = [item for item in account.signals if item.category != "Compliance program"]
    account.evidence = [item for item in account.evidence if item.category_hint != "compliance"]
    with flow.store.connect(write=True) as connection:
        flow.store.write_account(connection, account)
        for draft in account.drafts:
            flow.store.write_draft(connection, draft)
    result = flow.compute(flow.store.campaign(account.campaign_id), QUALITY, account.id, "run")
    status = {item.channel: item.status for item in result.account.drafts}
    assert status["handoff"] == "pending" and status["email"] == "approved"


def test_a_new_agent_sets_its_own_baseline_before_it_alerts():
    from signalops import monitor

    account = account_with(source("Acme signed a strategic partnership."))
    monitor.diff(account)
    account.signals = found_by(account, scout())
    assert monitor.diff(account, scouts=[scout()]) == []
    account.evidence.append(source("Acme is partnering with Initech.", "e2"))
    account.findings = []
    account.signals = found_by(account, scout())
    assert [item.kind for item in monitor.diff(account, at="2026-12-10T00:00:00+00:00", scouts=[scout()])] == ["new_source"]
    account.signal_history = {key: value for key, value in account.signal_history.items() if ":" in key}
    assert len(monitor.diff(account, at="2026-12-10T00:00:00+00:00", scouts=[scout()])) == 1  # Quiet at first, then a find.
    assert monitor.diff(account, scouts=[scout(version=2)]) == []


def test_an_agent_added_before_a_retry_does_no_work_where_signals_are_done(client):
    from signalops.main import app

    flow = app.state.workflow
    run = client.get("/api/runs").json()[0]
    account = next(item for item in run["steps"] if item["name"] == "Buying Signal Detection")["account_id"]
    made = demo_scout(client)
    client.put(f"/api/campaigns/{run['campaign_id']}/agents", json={"agents": [made["id"]]})
    flow.run_account(run["id"], flow.store.campaign(run["campaign_id"]), account)
    assert not [item for item in client.get("/api/runs").json()[0]["steps"] if item["agent_id"]]
