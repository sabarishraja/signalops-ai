"""What the first real research run got wrong: old news, a vendor's news, and agencies offered as targets."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from signalops import agents, providers
from signalops.models import Campaign
from signalops.providers import Classification
from tests.test_agents import live_account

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
