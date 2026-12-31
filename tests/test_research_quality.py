"""What the first real research run got wrong: old news, a vendor's news, and agencies offered as targets."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from signalops import agents, crew, providers
from signalops.models import Campaign
from signalops.providers import Classification
from tests.test_agents import fixture_account, live_account

LAUNCH = "Bolt Pay today announced the launch of its AI agents for merchants."


def days_ago(days):
    return (datetime.now(UTC).date() - timedelta(days=days)).isoformat()


def found(account, votes=None):
    return {item.category for item in agents.detect_signals(account, votes)}


@pytest.mark.parametrize("text,day", [
    ("Launch **PLEASANTON, CA — April 18, 2024 —** Veeva today announced", "2024-04-18"),
    ("SAINT PETERSBURG, FL, UNITED STATES, February 4, 2026 /EINPresswire.com/ -- RUX", "2026-02-04"),
    ("OSLO, March 3, 2025 - Bolt Pay today", "2025-03-03"),
    ("We were founded on April 18, 2024 in Oslo.", None),  # Not a dateline.
    ("April 18, 2024 — One thing. May 2, 2024 — Another.", None),  # A list of news.
    ("February 31, 2024 — No such day.", None), ("March 3, 2099 — Not yet.", None), ("", None),
])
def test_a_press_release_is_dated_by_its_dateline(text, day):
    assert providers.dateline(text) == day


@pytest.mark.parametrize("published,counts", [(days_ago(30), True), (days_ago(360), True), (days_ago(400), False), (None, True)])
def test_a_launch_from_over_a_year_ago_is_a_near_miss(published, counts):
    account = live_account(LAUNCH)
    account.evidence[0].published_at = published
    vote = [Classification(evidence_id="e1", category="ai_launch", quote="announced the launch of its AI agents")]
    assert found(account) == found(account, vote) == ({"AI product launch"} if counts else set())
    misses = agents.near_misses(account)
    assert [item.reason for item in misses] == ([] if counts else [f"It was published on {published}, too long ago to be a reason to write now."])


def test_an_old_date_does_not_hide_hiring_or_technical_work():
    account = live_account("We are hiring a platform engineer. We migrated billing to Kubernetes.")
    account.evidence[0].published_at = days_ago(900)
    assert found(account) == {"Platform engineering hiring", "Kubernetes adoption"}


@pytest.mark.parametrize("sentence,theirs", [
    ("Microsoft’s 2026 Wave 1 release for Business Central offers a strong mix of AI innovation.", False),
    ("This week, Google announced new AI agents.", False),
    ("Google Cloud has introduced AI agents for banks.", False),
    ("Microsoft’s partner Bolt Pay launched AI agents.", True),
    ("Google’s models power the AI agents we launched, introducing AI to merchants.", True),
    ("Bolt Pay launched AI agents in Microsoft’s marketplace.", True),
    ("Microsoft’s 2026 release is here. This release introduces AI agents.", False),
    ("Microsoft’s 2026 release is here. Bolt Pay is ready. This launch by Bolt Pay introduces AI agents.", True),
    ("Bolt Pay has news. This release introduces AI agents.", True),
    ("Metadata tools launched with AI agents.", True),  # Not Meta.
])
def test_a_vendors_news_is_not_the_companys(sentence, theirs):
    account = live_account(sentence)
    quote = sentence.rstrip(".").split(". ")[-1]
    vote = [Classification(evidence_id="e1", category="ai_launch", quote=quote)]
    assert found(account) == found(account, vote) == ({"AI product launch"} if theirs else set())
    assert bool(agents.near_misses(account)) != theirs


@pytest.mark.parametrize("text,agency", [
    ("Acme Labs, an AI-native product engineering and software development company, today announced", True),
    ("Acme Labs is a leading digital agency in Oslo.", True), ("Acme Labs (Oslo) is an IT services provider.", True),
    ("Acme Labs is a consultancy.", True), ("Acme Labs is a CRM for every marketing agency.", False),
    ("Acme Labs, a payments company, hired a consulting firm.", False), ("Acme Labs launched AI agents. Birch is a digital agency.", False),
])
def test_an_agency_is_recognised_only_by_its_own_introduction(text, agency):
    assert providers.is_agency("Acme Labs", text) is agency


@pytest.mark.parametrize("industry,kept", [("Business software", []), ("IT services", ["acmelabs.com"])])
def test_agencies_are_offered_only_to_campaigns_that_want_them(monkeypatch, industry, kept):
    rows = [{"name": "Acme Labs", "domain": "acmelabs.com", "source": 0, "reason": "Launched AI services."}]
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {"choices": [{"message": {"content": json.dumps({"companies": rows})}}]})
    hit = providers.SearchHit("https://news.example/a", "Acme Labs launches AI services", "Acme Labs, a software development company, launched AI services.")
    campaign = Campaign(name="Live", id="live", created_at="2026-12-07", industry=industry)
    assert [item.domain for item in providers.OpenAIClassifier("https://provider.example", "key", "model").extract_companies([hit], campaign)] == kept


# ---- The second run ------------------------------------------------------------------------------

@pytest.mark.parametrize("category,sentence,counts", [
    ("ai_scale", "The announcement marks the formal availability of the two core products of Bolt Pay.", False),
    ("ai_scale", "We now route requests across two model providers.", True),
    ("api_expansion", "September was a busy month but it is always good to look back.", False),
    ("api_expansion", "Partners can now build on our payments API.", True),
    ("modernization", "Bolt Pay today unveiled its cloud-native technology stack.", False),
    ("modernization", "We retired our mainframe in the spring.", True),
])
def test_a_model_quote_must_mention_what_its_category_is_about(category, sentence, counts):
    votes = [Classification(evidence_id="e1", category=category, quote=sentence.rstrip("."))]
    assert (agents.RULES[category].label in found(live_account(sentence), votes)) is counts


def test_every_category_is_explained_to_the_model_and_its_label_fits_its_subject():
    assert set(agents.MEANINGS) == set(agents.SUBJECT) == set(agents.RULES)


def test_the_model_is_told_what_each_category_means(monkeypatch):
    sent = {}
    monkeypatch.setattr(providers, "_provider_post", lambda url, key, body, *rest, **more: sent.update(body) or {
        "choices": [{"message": {"content": '{"classifications": []}'}}]})
    providers.OpenAIClassifier("https://provider.example", "key", "model").classify(live_account(LAUNCH).evidence, agents.MEANINGS)
    assert all(f"{key}: {meaning}" in sent["messages"][0]["content"] for key, meaning in agents.MEANINGS.items())


def test_another_result_may_show_that_a_company_is_an_agency(monkeypatch):
    rows = [{"name": "Acme Labs", "domain": "acmelabs.com", "source": 0, "reason": "Launched AI services."}]
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {"choices": [{"message": {"content": json.dumps({"companies": rows})}}]})
    hits = [providers.SearchHit("https://news.example/a", "Acme Labs launches AI services", "Acme Labs has news."),
            providers.SearchHit("https://news.example/b", "Acme Labs", "Acme Labs is a consultancy.")]
    campaign = Campaign(name="Live", id="live", created_at="2026-12-07", industry="Financial services")
    assert providers.OpenAIClassifier("https://provider.example", "key", "model").extract_companies(hits, campaign) == []


@pytest.mark.parametrize("industry,warned", [("Business software", True), ("Marketing agencies", False)])
def test_an_agency_found_by_the_research_is_checked_before_outreach(industry, warned):
    account = live_account("Bolt Pay, a software development company, today announced the launch of its AI agents.")
    account.signals = agents.detect_signals(account)
    action = agents.prioritize(account, Campaign(name="Live", id="live", created_at="2026-12-07", industry=industry))
    assert (action.next_step == "Check that it buys, not competes") is warned
    assert any("agency" in item for item in action.gaps) is warned


@pytest.mark.parametrize("line,same", [
    ("I saw that Bolt Pay unveiled a cloud-native ledger for small shops.", True),
    ("They unveiled a cloud-native ledger for small shops.", True),
    ("Bolt Pay unveiled a cloud-native ledger for large banks.", False),
    ("Bolt Pay plans to open an office in Oslo.", False),  # In the source, but a plan.
    ("A ledger.", False),
])
def test_only_a_word_for_word_fact_is_out_of_the_models_hands(line, same):
    account = live_account("")
    text = "Today Bolt Pay unveiled a cloud-native ledger for small shops. Bolt Pay plans to open an office in Oslo."
    assert crew.repeats(line, text, account) is same


def crew_of(subject, last="How do you route model traffic today?"):
    """Two rounds of a writer whose email has this subject, checked by the rules."""
    class Writer:
        name, revises = "model", True

        def write(self, account, feedback):
            written = agents.template_copy(account)
            body, refs = written["email"]
            return {**written, "email": (f"Subject: {subject}\n\nHi team,\n\nI saw a public update about your AI product launch. {last}", refs)}

    account, _ = fixture_account()
    drafts, trace = crew.run_crew(account, Writer(), crew.RuleChecker())
    return next(item for item in drafts if item.channel == "email"), [item.action for item in trace]


def test_a_vague_subject_costs_the_subject_and_not_the_email():
    email, actions = crew_of("Major update from Aster Relay")
    assert email.body.startswith("Subject: Aster Relay and AI product launch\n") and "How do you route model traffic today?" in email.body
    assert email.body == email.generated_body and email.review.rounds == 2
    assert not any(line.kind == "unsupported" for line in email.review.lines)
    assert "retitled" in actions and "replaced" not in actions


def test_a_second_untraced_line_still_costs_the_email():
    email, actions = crew_of("Major update from Aster Relay", "You doubled revenue in Europe.")
    assert "doubled" not in email.body and "replaced" in actions and "retitled" not in actions


@pytest.mark.parametrize("excerpt,shown", [
    ("Bolt Pay raised money. It makes a sol", "Bolt Pay raised money."),
    ("Bolt Pay raised money. " + "It sells a solution " * 60, "Bolt Pay raised money."),
    ("Bolt Pay raised money.", "Bolt Pay raised money."), ("He said “we did it.”", "He said “we did it.”"),
    ("Bolt Pay grew. It entered the U.S. market with Birch Inc. and", "Bolt Pay grew."),
    ("Bolt Pay raises 1.5 million", "Bolt Pay raises 1.5 million"), ("", ""),
])
def test_the_writer_is_shown_whole_sentences(excerpt, shown):
    assert crew.whole(excerpt) == shown


def test_a_long_text_without_sentences_is_cut_between_words():
    assert set(crew.whole("solution " * 300).split()) == {"solution"}


def test_an_abbreviation_does_not_end_a_line_but_a_sentence_after_it_is_still_judged():
    assert agents.split_lines("Bolt Pay entered the U.S. market. It grew.") == ["Bolt Pay entered the U.S. market.", "It grew."]
    assert agents.split_lines("Bolt Pay entered the U.S. You doubled revenue.") == ["Bolt Pay entered the U.S.", "You doubled revenue."]


def test_without_a_product_to_pitch_the_model_is_not_asked():
    class Writer:
        name, revises = "model", True

        def write(self, account, feedback):
            raise AssertionError("asked")

    account, _ = fixture_account()
    account.recommendations = []
    drafts, trace = crew.run_crew(account, Writer(), crew.RuleChecker())
    assert len(drafts) == 6 and "fell back" not in [item.action for item in trace]
