import pytest

from signalops.agents import (
    detect_signals, generate_drafts, match_products, recommend_personas, score_account, verify_draft,
)
from signalops.models import Account, Campaign
from signalops.providers import DemoResearch
from signalops.sellers import load_sellers

PRODUCTS = load_sellers()["kong"].products


def fixture_account(domain="aster-relay.example"):
    campaign = Campaign(id="demo", created_at="2026-12-07", name="Test")
    provider = DemoResearch()
    candidate = next(row for row in provider.discover(campaign) if row.domain == domain)
    account = Account(
        id=domain, campaign_id=campaign.id, name=candidate.name, description=candidate.description,
        domain=domain, mode="demo", industry=candidate.industry, created_at=campaign.created_at,
        updated_at=campaign.created_at, geography=candidate.geography, size=candidate.size,
        discovery_reason=candidate.reason, origin=candidate.origin, urls=candidate.urls,
    )
    account.evidence, account.research_notes = provider.research(account)
    account.signals = detect_signals(account)
    account.recommendations = match_products(account, campaign, PRODUCTS)
    account.personas = recommend_personas(account, PRODUCTS)
    return account, campaign


def test_aster_score_is_deterministic():
    account, campaign = fixture_account()
    assert [part.points for part in score_account(account, campaign)] == [25, 25, 20, 15, 9, 5]
    assert account.recommendations[0].product == "Kong AI Gateway"


def test_foreign_evidence_cannot_support_a_recommendation():
    account, campaign = fixture_account()
    for signal in account.signals:
        signal.evidence_ids = ["some-other-account-evidence"]
    assert match_products(account, campaign, PRODUCTS) == []
    assert [part.points for part in score_account(account, campaign)] == [25, 0, 0, 0, 9, 0]


def test_review_requires_account_owned_references():
    account, _ = fixture_account()
    draft = generate_drafts(account)[0]
    assert verify_draft(draft, account).status == "pass"
    draft.evidence_ids.append("some-other-account-evidence")
    review = verify_draft(draft, account)
    assert review.status == "needs_review"
    assert any("account-owned" in issue for issue in review.issues)


def test_review_flags_unverified_people():
    account, _ = fixture_account()
    draft = generate_drafts(account)[0]
    draft.body = draft.body.replace("Hi team", "Hi Morgan Example")
    assert verify_draft(draft, account).status == "needs_review"


def live_account(excerpt):
    from signalops.models import Evidence
    account = Account(
        id="live", campaign_id="c", name="Bolt Pay", description="", domain="boltpay.example", mode="live",
        industry="", created_at="2026-12-07", updated_at="2026-12-07", geography="", size="",
        discovery_reason="", origin="", urls=[],
    )
    account.evidence = [Evidence(
        id="e1", title="News", url="https://boltpay.example/news", excerpt=excerpt,
        retrieved_at="2026-12-07", source_type="Public webpage", origin="Test",
    )]
    return account


def test_grounded_model_vote_adds_a_signal_with_its_quote():
    from signalops.providers import Classification
    text = "Bolt Pay launched AI agents for merchants. Our developer platform now serves partners."
    account = live_account(text)
    votes = [
        Classification(evidence_id="e1", category="developer_platform", quote="Our developer platform now serves partners"),
        Classification(evidence_id="e1", category="multi_cloud", quote="This sentence is not in the source"),
    ]
    signals = {signal.category: signal for signal in detect_signals(account, votes)}
    assert set(signals) == {"AI product launch", "Developer platform launch"}
    assert "developer platform now serves" in signals["Developer platform launch"].explanation


def test_rule_and_model_agreement_is_high_confidence():
    from signalops.providers import Classification
    account = live_account("Bolt Pay launched AI agents for merchants.")
    votes = [Classification(evidence_id="e1", category="ai_launch", quote="Bolt Pay launched AI agents for merchants")]
    assert [signal.confidence for signal in detect_signals(account, votes)] == ["High"]


def test_hedged_model_quote_is_ignored():
    from signalops.providers import Classification
    account = live_account("Bolt Pay could migrate to microservices next year.")
    votes = [Classification(evidence_id="e1", category="microservices", quote="Bolt Pay could migrate to microservices")]
    assert detect_signals(account, votes) == []


@pytest.mark.parametrize("text, category, quote", [
    ("We may launch an AI assistant for merchants.", "ai_launch", "launch an AI assistant for merchants"),
    ("Bolt Pay is considering whether to migrate to microservices.", "microservices", "migrate to microservices"),
    ("Bolt Pay plans to migrate to microservices.", "microservices", "migrate to microservices"),
    ("Our customers raised a Series B this year.", "funding", "raised a Series B this year"),
])
def test_a_model_cannot_quote_around_a_hedge(text, category, quote):
    from signalops.providers import Classification
    assert detect_signals(live_account(text), [Classification(evidence_id="e1", category=category, quote=quote)]) == []


def test_a_launch_announced_politely_or_in_may_still_counts():
    for text in ("We would like to announce that Bolt Pay launched AI agents.", "In May Bolt Pay launched AI agents."):
        assert [signal.category for signal in detect_signals(live_account(text))] == ["AI product launch"], text


def test_model_only_signal_is_low_confidence():
    from signalops.providers import Classification
    account = live_account("Our developer platform now serves partners.")
    votes = [Classification(evidence_id="e1", category="developer_platform", quote="Our developer platform now serves partners")]
    assert [signal.confidence for signal in detect_signals(account, votes)] == ["Low"]


def timing_account(*excerpts):
    from signalops.models import Evidence
    account = live_account(excerpts[0])
    account.name, account.domain = "Northwind", "northwind.example"
    account.evidence = [
        Evidence(id=f"e{index}", title=f"Source {index}", url=f"https://northwind.example/{index}", excerpt=text,
                 retrieved_at="2026-12-01T00:00:00+00:00", source_type="Public webpage", published_at="2026-11-20",
                 origin="Public webpage")
        for index, text in enumerate(excerpts)
    ]
    return account


def test_timing_signal_is_labeled_and_counts_toward_score_without_a_product():
    account = timing_account("Northwind closed a $12 million Series A led by two seed funds.")
    campaign = Campaign(id="c", created_at="2026-12-07", name="Test")
    account.signals = detect_signals(account)
    assert [(signal.category, signal.relevance) for signal in account.signals] == [("Funding round", "Timing trigger")]
    # Kong's products list no timing categories, so funding alone suggests no product.
    assert match_products(account, campaign, PRODUCTS) == []
    strength = next(part for part in score_account(account, campaign) if part.label == "Buying-signal strength")
    assert strength.points == 8


def test_handoff_names_the_timing_signal_and_cites_its_source():
    account = timing_account(
        "Northwind is migrating its order system to independently deployed microservices.",
        "Northwind appointed a new Chief Technology Officer this month.",
    )
    campaign = Campaign(id="c", created_at="2026-12-07", name="Test")
    account.signals = detect_signals(account)
    account.recommendations = match_products(account, campaign, PRODUCTS)
    account.personas = recommend_personas(account, PRODUCTS)
    drafts = {draft.channel: draft for draft in generate_drafts(account)}
    assert "Why now: the sources also describe a new leadership hire." in drafts["handoff"].body
    assert drafts["handoff"].evidence_ids == ["e0", "e1"]
    assert drafts["email"].evidence_ids == ["e0"]
    review = verify_draft(drafts["handoff"], account)
    assert review.status == "pass", review.issues
    assert any(line.kind == "evidence" and line.evidence_id == "e1" for line in review.lines)


def test_timing_led_linkedin_note_reads_as_news():
    from signalops.models import PersonaTemplate, Product
    product = Product(
        id="audit", name="Audit Desk", url="https://seller.example/audit", description="Audit evidence software.",
        categories=["compliance"], problem="Audit evidence often lives in spreadsheets.", value="One audit workspace.",
        question="How is audit evidence collected today?", disqualifier="No audit planned.",
        personas=[PersonaTemplate(role="Head of Compliance", responsibilities="Owns audits.", priorities="Pass audits.",
                                  concerns="Manual work.", angle="Less audit prep.")],
    )
    account = timing_account("Northwind achieved SOC 2 Type II compliance after a long audit.")
    campaign = Campaign(id="c", created_at="2026-12-07", name="Test")
    account.signals = detect_signals(account)
    account.recommendations = match_products(account, campaign, [product])
    account.personas = recommend_personas(account, [product])
    linkedin = next(draft for draft in generate_drafts(account) if draft.channel == "linkedin")
    assert linkedin.body.startswith("Hi, I saw the news about Northwind’s compliance certification work.")
    assert verify_draft(linkedin, account).status == "pass"
