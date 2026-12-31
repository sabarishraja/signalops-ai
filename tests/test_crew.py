import json

import pytest

from signalops import crew, providers
from signalops.agents import CHANNELS
from tests.test_agents import fixture_account

INVENTED = "Your CEO told me you are replacing everything next week."


def model():
    return providers.OpenAIClassifier("https://provider.example", "demo-key", "model")


def written(account, extra=""):
    """A model response that reuses the clean template copy, optionally with one invented sentence."""
    template = crew.TemplateWriter().write(account, {})
    refs = {item.id: f"E{index + 1}" for index, item in enumerate(account.evidence)}
    return {"drafts": {
        channel: {"body": body + (" " + extra if extra and channel == "linkedin" else ""), "evidence_ids": [refs[i] for i in ids]}
        for channel, (body, ids) in template.items()
    }}


class FakeProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts = []

    def __call__(self, url, key, payload, service, timeout=0):
        self.prompts.append(payload["messages"][-1]["content"])
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return {"choices": [{"message": {"content": json.dumps(response)}}]}


def all_supported():
    return {"lines": []}


def test_template_crew_one_round_and_trace():
    account, _ = fixture_account()
    drafts, trace = crew.run_crew(account, crew.TemplateWriter(), crew.RuleChecker())
    assert [draft.channel for draft in drafts] == list(CHANNELS)
    assert [message.agent for message in trace] == ["Writer", "Fact-checker"]
    assert all(draft.review.rounds == 1 and draft.review.lines for draft in drafts)


def test_model_crew_revises_once_with_feedback(monkeypatch):
    account, _ = fixture_account()
    fake = FakeProvider([written(account, INVENTED), all_supported(), written(account), all_supported()])
    monkeypatch.setattr(providers, "_provider_post", fake)
    drafts, trace = crew.run_crew(account, crew.ModelWriter(model()), crew.ModelChecker(model()))
    assert len(fake.prompts) == 4
    assert INVENTED in fake.prompts[2]
    linkedin = next(draft for draft in drafts if draft.channel == "linkedin")
    assert INVENTED not in linkedin.body
    assert linkedin.review.rounds == 2
    assert [message.agent for message in trace] == ["Writer", "Fact-checker", "Writer", "Fact-checker"]


def test_model_checker_can_only_downgrade(monkeypatch):
    account, _ = fixture_account()
    drafts, _ = crew.run_crew(account, crew.TemplateWriter(), crew.RuleChecker())
    email = drafts[0]
    claim = next(index for index, line in enumerate(email.review.lines) if line.kind == "evidence")
    verdicts = {"lines": [
        {"index": f"0.{claim}", "supported": False, "reason": "The source does not say this."},
        {"index": "0.1", "supported": True, "reason": "Fine."},
    ]}
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([verdicts]))
    for draft in drafts:
        draft.review.lines[0].kind = draft.review.lines[0].kind  # untouched
    crew.ModelChecker(model()).check(drafts, account)
    assert email.review.lines[claim].kind == "unsupported"
    assert "does not say" in email.review.lines[claim].note
    assert email.review.lines[1].kind == "ask"  # "supported" never upgrades a line


def test_model_writer_strips_citation_markers(monkeypatch):
    account, _ = fixture_account()
    response = written(account)
    response["drafts"]["linkedin"]["body"] = "Hi, I saw Aster Relay's work on AI product launch [E1]. Open to connecting?"
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([response]))
    result = crew.ModelWriter(model()).write(account, {})
    assert "[E1]" not in result["linkedin"][0]
    assert result["linkedin"][0].startswith("Hi, I saw Aster Relay's work on AI product launch.")


def test_model_writer_drops_foreign_evidence(monkeypatch):
    account, _ = fixture_account()
    response = written(account)
    response["drafts"]["email"]["evidence_ids"] = ["E1", "E99", "some-other-account-source"]
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([response]))
    result = crew.ModelWriter(model()).write(account, {})
    assert result["email"][1] == [account.evidence[0].id]


def test_model_failure_falls_back_and_is_traced(monkeypatch):
    account, _ = fixture_account()
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([providers.ProviderError("Model provider is unavailable.")]))
    drafts, trace = crew.run_crew(account, crew.ModelWriter(model()), crew.RuleChecker())
    assert len(drafts) == len(CHANNELS)
    assert "fell back" in trace[0].detail.casefold()
    assert all(draft.review.rounds == 1 for draft in drafts)


def test_malformed_model_output_falls_back(monkeypatch):
    account, _ = fixture_account()
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([{"drafts": "nope"}]))
    drafts, trace = crew.run_crew(account, crew.ModelWriter(model()), crew.RuleChecker())
    assert "fell back" in trace[0].detail.casefold()


def test_call_budget_never_exceeds_four(monkeypatch):
    account, _ = fixture_account()
    fake = FakeProvider([written(account, INVENTED), all_supported()] * 5)
    monkeypatch.setattr(providers, "_provider_post", fake)
    crew.run_crew(account, crew.ModelWriter(model()), crew.ModelChecker(model()), max_rounds=5)
    assert len(fake.prompts) <= 4


def test_a_draft_that_still_has_an_unsourced_line_becomes_the_template(monkeypatch):
    account, _ = fixture_account()
    bad = written(account, INVENTED)
    bad["drafts"]["email"]["body"] += " How is that going today?"  # A clean draft stays the model's own.
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([bad, all_supported(), bad, all_supported()]))
    drafts, trace = crew.run_crew(account, crew.ModelWriter(model()), crew.ModelChecker(model()))
    found = {draft.channel: draft for draft in drafts}
    assert found["linkedin"].body == crew.TemplateWriter().write(account, {})["linkedin"][0]
    assert found["email"].body.endswith("How is that going today?")
    assert all(line.kind != "unsupported" for draft in drafts for line in draft.review.lines)
    assert all(draft.review.rounds == 2 for draft in drafts)
    assert trace[-1].agent == "Fact-checker" and trace[-1].action == "replaced" and "linkedin" in trace[-1].detail and "email" not in trace[-1].detail


def test_a_line_the_model_checker_refuses_also_leads_to_the_template(monkeypatch):
    account, _ = fixture_account()
    draft = written(account)
    draft["drafts"]["linkedin"]["body"] = "Hi, I saw Aster Relay's work on AI product launch. Open to connecting?"
    refused = {"lines": [{"index": f"1.{line}", "supported": False, "reason": "Not in the source."} for line in range(3)]}
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([draft, refused, draft, refused]))
    drafts, _ = crew.run_crew(account, crew.ModelWriter(model()), crew.ModelChecker(model()))
    assert drafts[1].body == crew.TemplateWriter().write(account, {})["linkedin"][0]


def test_the_writer_gets_the_sellers_own_sentences(monkeypatch):
    account, _ = fixture_account()
    fake = FakeProvider([written(account)])
    monkeypatch.setattr(providers, "_provider_post", fake)
    crew.ModelWriter(model()).write(account, {})
    sent, first = json.loads(fake.prompts[0])["recommendation"], account.recommendations[0]
    assert sent["pitch"] == [first.problem, f"{first.product} may help with that.", first.value]
    assert "problem" not in sent and "value" not in sent


def test_the_model_does_not_judge_the_sellers_own_sentences_but_does_judge_a_rewording(monkeypatch):
    account, _ = fixture_account()
    first = account.recommendations[0]
    reworded = f"{first.product} may bring routing and access policies into a layer."
    copy = crew.TemplateWriter().write(account, {})
    copy["cold_call"] = (" ".join([*crew.pitch(first), reworded]), copy["cold_call"][1])
    fake = FakeProvider([all_supported()])
    monkeypatch.setattr(providers, "_provider_post", fake)
    drafts = crew.agents.build_drafts(account, copy)
    crew.ModelChecker(model()).check(drafts, account)
    asked = [item["line"] for item in json.loads(fake.prompts[0])["lines"] if item["index"].startswith("2.")]
    assert asked == [reworded]
    assert all(line.kind == "seller" for line in drafts[2].review.lines)


def test_the_writer_knows_what_each_channel_is(monkeypatch):
    account, _ = fixture_account()
    fake = FakeProvider([written(account)])
    monkeypatch.setattr(providers, "_provider_post", fake)
    crew.ModelWriter(model()).write(account, {})
    channels = json.loads(fake.prompts[0])["channels"]
    assert set(channels) == set(CHANNELS) and all(item["purpose"] for item in channels.values())
    assert "colleague" in channels["handoff"]["purpose"]


def test_long_model_draft_is_replaced(monkeypatch):
    account, _ = fixture_account()
    response = written(account)
    response["drafts"]["linkedin"]["body"] = "Hi. " + "word " * 80
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([response, all_supported(), response, all_supported()]))
    drafts, _ = crew.run_crew(account, crew.ModelWriter(model()), crew.ModelChecker(model()))
    linkedin = next(draft for draft in drafts if draft.channel == "linkedin")
    assert linkedin.review.issues == [] and "word word" not in linkedin.body


@pytest.mark.parametrize("bad", [{"lines": [{"index": "9.9", "supported": False, "reason": "x"}]}])
def test_checker_ignores_unknown_line_indexes(monkeypatch, bad):
    account, _ = fixture_account()
    drafts, _ = crew.run_crew(account, crew.TemplateWriter(), crew.RuleChecker())
    monkeypatch.setattr(providers, "_provider_post", FakeProvider([bad]))
    crew.ModelChecker(model()).check(drafts, account)
    assert all(line.kind != "unsupported" for draft in drafts for line in draft.review.lines)


# ---- Workflow integration ---------------------------------------------------------------------

from tests.test_api import accounts, campaign_run, checked  # noqa: E402


def outreach_steps(client, campaign_id):
    run = checked(client.get("/api/runs", params={"campaign_id": campaign_id}))[0]
    return [step for step in run["steps"] if step["name"] == "Outreach Generation"]


def test_demo_run_records_crew_trace(client):
    campaign_id = campaign_run(client)
    steps = outreach_steps(client, campaign_id)
    assert steps
    for step in steps:
        assert [item["agent"] for item in step["trace"]] == ["Writer", "Fact-checker"]
        assert "templates" in step["trace"][0]["detail"]
    quality = [step for step in checked(client.get("/api/runs", params={"campaign_id": campaign_id}))[0]["steps"]
               if step["name"] == "Quality Verification"]
    assert all(step["trace"] and step["trace"][0]["agent"] == "Fact-checker" for step in quality)
    top = accounts(client, campaign_id)[0]
    drafts = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"]
    assert all(draft["review"]["lines"] for draft in drafts)


def test_edit_reattributes_lines(client, monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: calls.append(1))
    campaign_id = campaign_run(client)
    top = accounts(client, campaign_id)[0]
    draft = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"][1]
    edited = checked(client.patch(f"/api/drafts/{draft['id']}", json={"body": draft["body"] + " We guarantee new customers by Friday."}))
    assert any(line["kind"] == "unsupported" and "guarantee" in line["text"] for line in edited["review"]["lines"])
    assert calls == []


def test_live_campaign_uses_model_crew(client, monkeypatch):
    from signalops.models import Evidence
    from signalops.providers import LiveResearch

    def research(self, account):
        return [Evidence(
            id=account.id + "-launch", title="Launch", url="https://acme.example/news", source_type="Public webpage",
            excerpt="Acme announced the launch of AI agents for its customers.", retrieved_at="2026-12-10T00:00:00+00:00",
            published_at="2026-12-01", origin="Controlled public fetch",
        )], []

    def respond(url, key, payload, service, timeout=0):
        system = payload["messages"][0]["content"]
        user = json.loads(payload["messages"][1]["content"])
        if system.startswith("You write"):
            body = {channel: ("Subject: AI product launch\n\n" if channel in ("email", "follow_up") else "")
                    + "I saw your AI product launch. Open to a short conversation?" for channel in user["channels"]}
            content = {"drafts": {channel: {"body": text, "evidence_ids": ["E1"]} for channel, text in body.items()}}
        elif "fact-checker" in system:
            content = {"lines": []}
        else:
            raise providers.ProviderError("Classification is not part of this test.")
        return {"choices": [{"message": {"content": json.dumps(content)}}]}

    monkeypatch.setattr(LiveResearch, "research", research)
    monkeypatch.setattr(providers, "_provider_post", respond)
    client.app.state.workflow.model = model()
    campaign_id = campaign_run(client, mode="live", urls=["https://acme.example/"])
    step = outreach_steps(client, campaign_id)[0]
    assert "with model" in step["trace"][0]["detail"]
    assert "model and rules" in step["trace"][1]["detail"]
    top = accounts(client, campaign_id)[0]
    email = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"][0]
    assert email["body"].endswith("I saw your AI product launch. Open to a short conversation?")


def test_model_crew_skipped_for_accounts_without_signals(client, monkeypatch):
    from signalops.models import Evidence
    from signalops.providers import LiveResearch

    def research(self, account):
        return [Evidence(
            id=account.id + "-about", title="About", url="https://quiet.example/about", source_type="Public webpage",
            excerpt="Quiet Co makes accounting software for small offices.", retrieved_at="2026-12-10T00:00:00+00:00",
            origin="Controlled public fetch",
        )], []

    calls = []

    def respond(url, key, payload, service, timeout=0):
        calls.append(payload["messages"][0]["content"][:20])
        raise providers.ProviderError("No model in this test.")

    monkeypatch.setattr(LiveResearch, "research", research)
    monkeypatch.setattr(providers, "_provider_post", respond)
    client.app.state.workflow.model = model()
    campaign_id = campaign_run(client, mode="live", urls=["https://quiet.example/"])
    step = outreach_steps(client, campaign_id)[0]
    assert "templates" in step["trace"][0]["detail"]
    assert not any(call.startswith("You write") for call in calls)
