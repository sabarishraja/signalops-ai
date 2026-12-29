"""Writing rules: what breaks one, what that holds, and whose drafts it touches."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from signalops import crew, providers, public, style
from signalops.models import WritingRules
from tests.people import OWNER, join, sign_in
from tests.test_agents import fixture_account
from tests.test_crew import INVENTED, FakeProvider, all_supported, model, written
from tests.test_public import as_visitor, public_client  # noqa: F401

URL = "/api/writing-rules"
HELD = "Writing rule: "


def rules(*avoid, **more):
    return WritingRules(avoid=list(avoid), **more)


def drafts_for(given=None):
    account, _ = fixture_account()
    return account, crew.run_crew(account, crew.TemplateWriter(), crew.RuleChecker(), rules=given)[0]


# ---- What breaks a rule ----------------------------------------------------------------------------

@pytest.mark.parametrize(("phrase", "body", "broken"), [
    ("circle back", "Happy to Circle\n back soon.", True),
    ("circle back", "Happy to circle backwards.", False),
    ("synergy", "Synergy, at last.", True),
    ("synergy", "Synergyless.", False),
    ("don't miss", "Don’t miss this.", True),
    ("don’t miss", "Don't miss this.", True),
    ("c++", "We use C++ here.", True),
    ("🚀", "Launch🚀now", True),
    (".*", "Any text at all.", False),
])
def test_a_phrase_matches_whole_words_in_any_case(phrase, body, broken):
    assert bool(style.broken("email", body, rules(phrase))) is broken


def test_length_and_exclamation_marks():
    long = "Subject: Hi\n\n" + "word " * 60
    assert style.broken("email", long, rules(email_words=50)) == [HELD + "this has 62 words. Your limit is 50."]
    assert style.broken("follow_up", long, rules(email_words=50))
    assert style.broken("linkedin", long, rules(email_words=50)) == []
    assert style.broken("linkedin", "Hello!", rules(no_exclamation=True)) == [HELD + "take out the exclamation marks."]
    assert style.broken("linkedin", "Hello!", rules()) == []


def test_the_internal_handoff_is_not_checked():
    assert style.broken("handoff", "Let us circle back!", rules("circle back", no_exclamation=True)) == []


def test_phrases_are_cleaned_and_limited():
    assert rules("  Circle   back ", "circle back", "", "Synergy").avoid == ["Circle back", "Synergy"]
    for bad in ({"avoid": ["x" * 61]}, {"avoid": [f"phrase {n}" for n in range(41)]}, {"email_words": 29}, {"email_words": 126}, {"tone": "nice"}):
        with pytest.raises(ValueError):
            WritingRules(**bad)


# ---- The crew --------------------------------------------------------------------------------------

def test_a_broken_rule_holds_the_draft_and_the_trace_says_so():
    account, _ = fixture_account()
    drafts, trace = crew.run_crew(account, crew.TemplateWriter(), crew.RuleChecker(), rules=rules("open to connecting"))
    held = [draft for draft in drafts if draft.review.status != "pass"]
    assert [draft.channel for draft in held] == ["linkedin"]
    assert held[0].review.issues == [HELD + "take out “open to connecting”."]
    assert trace[-1].agent == "Style check" and "1 of 5" in trace[-1].detail


def test_without_rules_nothing_changes():
    account, plain = drafts_for()
    _, empty = drafts_for(rules())
    assert [item.review for item in plain] == [item.review for item in empty]


def test_checking_again_replaces_old_style_issues_and_keeps_the_rest():
    _, drafts = drafts_for(rules("open to connecting"))
    linkedin = next(item for item in drafts if item.channel == "linkedin")
    linkedin.review.issues.insert(0, "Critical: Something else.")
    style.apply(linkedin, rules())
    assert linkedin.review.issues == ["Critical: Something else."] and linkedin.review.status == "needs_review"
    linkedin.review.issues = [HELD + "old."]
    style.apply(linkedin, rules())
    assert (linkedin.review.issues, linkedin.review.status, linkedin.review.score) == ([], "pass", 100)


def test_the_model_is_told_the_rules_and_revises_once(monkeypatch):
    account, _ = fixture_account()
    fake = FakeProvider([written(account, "Shall we circle back?"), all_supported(), written(account), all_supported()])
    monkeypatch.setattr(providers, "_provider_post", fake)
    given = rules("circle back", email_words=100)
    drafts, _ = crew.run_crew(account, crew.ModelWriter(model(), given), crew.ModelChecker(model()), rules=given)
    first, second = json.loads(fake.prompts[0]), json.loads(fake.prompts[2])
    assert first["writing_rules"]["avoid"] == ["circle back"] and first["channels"]["email"]["word_limit"] == 100
    assert second["feedback"]["linkedin"]["problems"] == [HELD + "take out “circle back”."]
    assert len(fake.prompts) == 4 and all(draft.review.status == "pass" for draft in drafts)


def test_a_revision_that_loses_a_source_is_not_kept_for_its_style(monkeypatch):
    account, _ = fixture_account()
    fake = FakeProvider([written(account, "Shall we circle back?"), all_supported(), written(account, INVENTED), all_supported()])
    monkeypatch.setattr(providers, "_provider_post", fake)
    given = rules("circle back")
    drafts, _ = crew.run_crew(account, crew.ModelWriter(model(), given), crew.ModelChecker(model()), rules=given)
    linkedin = next(item for item in drafts if item.channel == "linkedin")
    assert INVENTED not in linkedin.body and linkedin.review.issues == [HELD + "take out “circle back”."]


# ---- The routes ------------------------------------------------------------------------------------

def every_draft(client, headers=None):
    return [draft for item in client.get("/api/accounts", headers=headers).json()
            for draft in client.get(f"/api/accounts/{item['id']}", headers=headers).json()["drafts"]]


def ready(client, channel="linkedin"):
    return next(item for item in every_draft(client) if item["channel"] == channel and item["review"]["status"] == "pass")


def one(client, draft):
    return next(item for item in every_draft(client) if item["id"] == draft["id"])


def test_saving_holds_waiting_drafts_and_clearing_releases_them(client):
    assert client.get(URL).json() == {"avoid": [], "email_words": None, "no_exclamation": False}
    before = every_draft(client)
    draft = ready(client)
    saved = client.put(URL, json={"avoid": ["open to connecting"]}).json()
    assert saved["rules"]["avoid"] == ["open to connecting"] and saved["held"] >= 1
    held = one(client, draft)
    assert held["review"]["status"] == "needs_review" and held["version"] == draft["version"]
    refused = client.post(f"/api/drafts/{draft['id']}/approve")
    assert refused.status_code == 409 and "open to connecting" in refused.json()["detail"]
    fixed = client.patch(f"/api/drafts/{draft['id']}", json={"body": draft["body"].replace("Open to connecting?", "Can we connect?")}).json()
    assert fixed["review"]["status"] == "pass"
    assert client.post(f"/api/drafts/{draft['id']}/approve").status_code == 200
    assert client.put(URL, json={}).json()["held"] == 0
    assert [item for item in every_draft(client) if item["id"] != draft["id"]] == [item for item in before if item["id"] != draft["id"]]


def test_an_approval_outlives_a_new_rule_but_not_being_undone(client):
    campaign = client.get("/api/campaigns").json()[0]["id"]
    client.post(f"/api/campaigns/{campaign}/run")  # The sample gains a source on its second run, and none after that.
    draft = ready(client)
    assert client.post(f"/api/drafts/{draft['id']}/approve").status_code == 200
    client.put(URL, json={"avoid": ["open to connecting"]})
    assert client.post(f"/api/campaigns/{campaign}/run").status_code == 202
    kept = one(client, draft)
    assert kept["status"] == "approved" and kept["review"]["issues"] == []
    assert client.post(f"/api/drafts/{draft['id']}/approve").status_code == 200  # Repeating it changes nothing.
    undone = client.post(f"/api/drafts/{draft['id']}/unapprove").json()
    assert undone["review"]["issues"] == [HELD + "take out “open to connecting”."]


def test_new_runs_follow_the_rules(client):
    client.put(URL, json={"avoid": ["open to connecting"]})
    campaign = client.post("/api/campaigns", json={"name": "New", "mode": "demo"}).json()["id"]
    client.post(f"/api/campaigns/{campaign}/run")
    account = client.get(f"/api/accounts?campaign_id={campaign}").json()[0]
    drafts = client.get(f"/api/accounts/{account['id']}").json()["drafts"]
    assert {item["channel"] for item in drafts if item["review"]["status"] != "pass"} == {"linkedin"}
    [run] = client.get(f"/api/runs?campaign_id={campaign}").json()
    assert any(line["agent"] == "Style check" for step in run["steps"] for line in step["trace"])


def test_each_workspace_has_its_own_and_takes_them_along(client):
    acme = client.post("/api/workspaces", json={"name": "Acme"}).json()["id"]
    there = {"X-SignalOps-Workspace": acme}
    client.put(URL, json={"avoid": ["open to connecting"]}, headers=there)
    assert client.get(URL).json()["avoid"] == [] and ready(client)
    assert client.get(f"/api/workspaces/{acme}/download").json()["writing_rules"][0]["avoid"] == ["open to connecting"]
    assert client.delete(f"/api/workspaces/{acme}").status_code == 204
    with client.app.state.workflow.store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM writing_rules").fetchone()[0] == 0


def test_viewers_read_members_change_and_the_log_says_so(team):
    owner = sign_in(OWNER)
    member, viewer = join(owner, "member@team.example"), join(owner, "viewer@team.example", role="viewer")
    assert member.put(URL, json={"avoid": ["synergy"], "email_words": 90}).status_code == 200
    assert viewer.get(URL).json()["avoid"] == ["synergy"]
    assert viewer.put(URL, json={}).status_code == 403
    [event] = [item for item in owner.get("/api/audit").json() if item["action"] == "workspace.rules_changed"]
    assert event["summary"] == "1 phrase to avoid, emails up to 90 words"
    member.put(URL, json={"avoid": ["synergy"], "email_words": 90})  # The same again is not a change.
    assert len([item for item in owner.get("/api/audit").json() if item["action"] == "workspace.rules_changed"]) == 1


def test_a_demo_visitors_rules_never_touch_the_sample(public_client):  # noqa: F811
    mine, other = as_visitor("1.1.1.1"), as_visitor("2.2.2.2")
    sample = every_draft(public_client, other)
    assert public_client.put(URL, json={"avoid": ["open to connecting"]}, headers=mine).json()["held"] == 0
    assert every_draft(public_client, other) == sample and every_draft(public_client, mine) == sample
    assert public_client.get(URL, headers=other).json()["avoid"] == []
    flow = public_client.app.state.workflow
    public.cleanup(flow, lambda: None)
    assert public_client.get(URL, headers=mine).json()["avoid"] == ["open to connecting"]
    public.cleanup(flow, lambda: None, now=datetime.now(UTC) + timedelta(hours=25))
    assert public_client.get(URL, headers=mine).json()["avoid"] == []
