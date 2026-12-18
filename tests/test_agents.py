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


def test_model_only_signal_is_low_confidence():
    from signalops.providers import Classification
    account = live_account("Our developer platform now serves partners.")
    votes = [Classification(evidence_id="e1", category="developer_platform", quote="Our developer platform now serves partners")]
    assert [signal.confidence for signal in detect_signals(account, votes)] == ["Low"]
