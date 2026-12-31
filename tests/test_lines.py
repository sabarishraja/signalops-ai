import pytest

from signalops.agents import attribute_lines, coverage, generate_drafts, split_lines, verify_draft
from signalops.models import Campaign, QualityReview, Step
from signalops.providers import DemoResearch
from tests.test_agents import fixture_account

DOMAINS = [item.domain for item in DemoResearch().discover(Campaign(id="demo", created_at="2026-12-07", name="Test"))]


@pytest.mark.parametrize("domain", DOMAINS)
def test_template_drafts_are_fully_traced(domain):
    account, _ = fixture_account(domain)
    if not account.recommendations:
        pytest.skip("No recommendation: the fallback copy is a research request.")
    for draft in generate_drafts(account):
        lines = attribute_lines(draft.body, account)
        assert lines
        unsupported = [line.text for line in lines if line.kind == "unsupported"]
        assert not unsupported, (draft.channel, unsupported)


def test_unsupported_sentence_is_flagged():
    account, _ = fixture_account()
    lines = attribute_lines("Your CEO told me you are replacing everything next week.", account)
    assert [line.kind for line in lines] == ["unsupported"]


def test_question_is_ask():
    account, _ = fixture_account()
    assert attribute_lines("How do teams manage this today?", account)[0].kind == "ask"


def test_topic_sentence_links_evidence():
    account, _ = fixture_account()
    signal = account.signals[0]
    from signalops.agents import rule_for

    line = attribute_lines(f"I saw a public update about your {rule_for(signal).topic}.", account)[0]
    assert line.kind == "evidence"
    assert line.evidence_id == signal.evidence_ids[0]


def test_product_name_is_seller():
    account, _ = fixture_account()
    product = account.recommendations[0].product
    assert attribute_lines(f"{product} may help if that is an active priority.", account)[0].kind == "seller"


def test_split_lines_handles_labels_and_quotes():
    assert split_lines("Subject: Hi there\n\nExisting solution: “That makes sense. Why now?”") == [
        "Hi there", "That makes sense.", "Why now?",
    ]


def test_verify_sets_lines_and_unsupported_is_only_a_warning():
    account, _ = fixture_account()
    draft = next(item for item in generate_drafts(account) if item.channel == "linkedin")
    draft.body = draft.body + " Your CEO told me you are replacing everything next week."
    review = verify_draft(draft, account)
    assert any(line.kind == "unsupported" for line in review.lines)
    assert any("no traceable source" in item for item in review.suggestions)
    assert coverage(review.lines)[0] < coverage(review.lines)[1]


def test_old_payloads_load():
    QualityReview.model_validate({"status": "pass", "score": 100, "issues": [], "evidence_ids": [], "suggestions": []})
    Step.model_validate({"id": "s", "name": "x", "account_id": None, "status": "completed", "started_at": "t"})


def _signals(text):
    from signalops.evals import LABEL_TO_KEY, _account
    from signalops.agents import detect_signals

    return {LABEL_TO_KEY[item.category] for item in detect_signals(_account("t", "Acme", "acme.example", [text]))}


@pytest.mark.parametrize("text", [
    "Acme froze hiring for AI engineers until spring.",
    "Acme halted its rollout of AI agents after a pilot.",
    "Analysts predict Acme will launch AI agents soon.",
    "Industry watchers expect Acme to release an AI assistant.",
])
def test_paused_or_forecast_plans_are_not_signals(text):
    assert _signals(text) == set()


def test_machine_learning_hiring_is_ai_hiring():
    assert _signals("Acme is hiring a machine learning engineer for its search team.") == {"ai_hiring"}


def test_new_partners_plural_is_api_expansion():
    assert _signals("Acme signed new partners for its public API this spring.") == {"api_expansion"}


def test_one_shared_word_is_not_a_source():
    account, _ = fixture_account()
    assert attribute_lines("The CEO said this is the priority.", account)[0].kind == "unsupported"


def test_sign_off_is_framing():
    account, _ = fixture_account()
    assert attribute_lines("Looking forward to hearing from you.", account)[0].kind == "ask"


@pytest.mark.parametrize("line,kind", [
    ("Kong AI Gateway cuts costs by half.", "unsupported"), ("Kong AI Gateway helps teams lose control.", "unsupported"),
    ("AI product launch means you doubled revenue.", "unsupported"), ("Aster Relay’s AI product launch was the largest in Europe.", "unsupported"),
    ("Kong AI Gateway may help if that is an active priority.", "seller"), ("Hi, I saw Aster Relay’s work on AI product launch.", "evidence"),
])
def test_naming_a_product_or_a_topic_does_not_support_the_rest_of_the_line(line, kind):
    account, _ = fixture_account()
    assert [item.kind for item in attribute_lines(line, account)] == [kind]
