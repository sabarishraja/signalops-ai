import json
import socket

import httpx
import pytest

from signalops.models import Campaign, Evidence
from signalops import providers


@pytest.mark.parametrize("url", [
    "file:///public.txt",
    "http://127.0.0.1/",
    "https://10.0.0.1/",
    "http://169.254.169.254/",
    "http://[::1]/",
    "https://public.example:8443/",
    "https://user@public.example/",
])
def test_rejects_nonpublic_or_unsupported_urls(url):
    with pytest.raises(providers.ProviderError):
        providers.parse_public_url(url)


def test_rejects_nonpublic_dns_answer(monkeypatch):
    def fake_dns(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.4.7", port))]

    monkeypatch.setattr(providers.socket, "getaddrinfo", fake_dns)
    with pytest.raises(providers.ProviderError, match="non-public"):
        providers.resolve_public_url("https://company.example/")


def test_fixture_discovery_uses_no_network(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("Demo called network")

    monkeypatch.setattr(providers.socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(providers, "_provider_post", unexpected)
    campaign = Campaign(name="Demo", id="demo", created_at="2026-12-07")
    candidates = providers.DemoResearch().discover(campaign)
    assert len(candidates) == 6
    assert all(candidate.domain.endswith(".example") for candidate in candidates)


def test_provider_rate_limit_retries_once_and_hides_credentials(monkeypatch):
    calls = []
    original_client = httpx.Client

    def respond(request):
        calls.append(request)
        return httpx.Response(429, text="sensitive response")

    monkeypatch.setattr(
        providers.httpx, "Client",
        lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.setattr(providers.time, "sleep", lambda delay: None)
    with pytest.raises(providers.ProviderError, match="rate limit") as error:
        providers._provider_post("https://provider.example", "test-secret", {}, "Search provider")
    assert len(calls) == 2
    assert "test-secret" not in str(error.value)
    assert "sensitive response" not in str(error.value)


def test_model_only_accepts_supported_quotes_and_categories(monkeypatch):
    rows = [
        {"evidence_id": "known", "category": "ai_launch", "quote": "launched its AI product"},
        {"evidence_id": "foreign", "category": "ai_launch", "quote": "launched its AI product"},
        {"evidence_id": "known", "category": "other", "quote": "launched its AI product"},
        {"evidence_id": "known", "category": "ai_launch", "quote": "assumed a purchasing decision"},
    ]
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {
        "choices": [{"message": {"content": json.dumps({"classifications": rows})}}],
    })
    evidence = Evidence(
        id="known", title="News", url="https://company.example/news",
        excerpt="The company launched its AI product this week.",
        retrieved_at="2026-12-07", source_type="Public webpage", origin="Test",
    )
    classifier = providers.OpenAIClassifier("https://provider.example", "demo-key", "model")
    assert len(classifier.classify([evidence], {"ai_launch": "meaning"})) == 1


def test_malformed_model_output_is_actionable(monkeypatch):
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {"choices": []})
    classifier = providers.OpenAIClassifier("https://provider.example", "demo-key", "model")
    with pytest.raises(providers.ProviderError, match="classification schema"):
        classifier.classify([], {"ai_launch": "meaning"})


def test_same_site_redirects_only():
    assert providers.same_site("zendesk.com", "www.zendesk.com")
    assert providers.same_site("shop.example.co.uk", "www.example.co.uk")
    assert not providers.same_site("notion.so", "notion.com")
    assert not providers.same_site("example.co.uk", "other.co.uk")


def hits():
    return [
        providers.SearchHit("https://acmehealth.example/a", "Acme Health launches AI agents", "Acme Health launched AI agents."),
        providers.SearchHit("https://techcrunch.com/b", "Funding news", "Bolt Pay expands its public API platform."),
    ]


def test_host_discovery_skips_publishers():
    found = providers.LiveResearch.candidates_from_hosts(hits())
    assert [item.domain for item in found] == ["acmehealth.example"]


def test_model_company_extraction_is_grounded(monkeypatch):
    rows = [
        {"name": "Acme Health", "domain": "acmehealth.com", "source": 0, "reason": "Launched AI agents for clinicians."},
        {"name": "Invented Corp", "domain": "invented.com", "source": 0, "reason": "Not present in the result text."},
        {"name": "Bolt Pay", "domain": "https://www.boltpay.com/", "source": 1, "reason": "Expanding its public API."},
        {"name": "Out of range", "domain": "range.com", "source": 9, "reason": "Points at a missing result."},
    ]
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {
        "choices": [{"message": {"content": json.dumps({"companies": rows})}}],
    })
    classifier = providers.OpenAIClassifier("https://provider.example", "demo-key", "model")
    found = classifier.extract_companies(hits(), Campaign(name="Live", id="live", created_at="2026-12-07"))
    assert [item.domain for item in found] == ["acmehealth.com", "boltpay.com"]


def test_search_discovery_with_filters_only(monkeypatch):
    live = providers.LiveResearch("search-key")
    monkeypatch.setattr(live, "search_hits", lambda *args, **kwargs: hits())
    campaign = Campaign(name="Live", id="live", created_at="2026-12-07", mode="live", industry="Healthcare")
    live.require_discovery_input(campaign)
    assert [item.domain for item in live.discover(campaign)] == ["acmehealth.example"]


def test_filters_only_discovery_needs_search_key():
    campaign = Campaign(name="Live", id="live", created_at="2026-12-07", mode="live")
    with pytest.raises(providers.ProviderError, match="TAVILY_API_KEY"):
        providers.LiveResearch(None).require_discovery_input(campaign)


def test_large_pages_are_truncated_not_rejected():
    class Response:
        def __init__(self):
            self.left = providers.MAX_BYTES * 2

        def read1(self, size):
            block = min(size, self.left)
            self.left -= block
            return b"a" * block

    class Connection:
        sock = None

    body = providers._read(Connection(), Response(), providers.time.monotonic() + 5)
    assert len(body) == providers.MAX_BYTES


def test_publisher_like_hosts_are_skipped_without_a_model():
    found = providers.LiveResearch.candidates_from_hosts([
        providers.SearchHit("https://fintechnews.example/x", "Coverage", "Story"),
        providers.SearchHit("https://boltpay.example/x", "Bolt Pay launches AI", "Bolt Pay launched AI agents."),
    ])
    assert [item.domain for item in found] == ["boltpay.example"]


def test_model_companies_outside_the_market_are_dropped(monkeypatch):
    rows = [
        {"name": "Acme Health", "domain": "acmehealth.com", "source": 0, "reason": "Launched AI agents.",
         "operates_in_campaign_market": False},
        {"name": "Bolt Pay", "domain": "boltpay.com", "source": 1, "reason": "Expanding its public API."},
    ]
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {
        "choices": [{"message": {"content": json.dumps({"companies": rows})}}],
    })
    classifier = providers.OpenAIClassifier("https://provider.example", "demo-key", "model")
    found = classifier.extract_companies(hits(), Campaign(name="Live", id="live", created_at="2026-12-07"))
    assert [item.domain for item in found] == ["boltpay.com"]


def test_unverified_model_domain_is_checked_by_search(monkeypatch):
    live = providers.LiveResearch("search-key")
    unverified = providers.Candidate(
        name="Safe Rate", domain="safeyrate.com", origin="Model" + providers.UNVERIFIED_DOMAIN,
    )
    monkeypatch.setattr(live, "search_hits", lambda *args, **kwargs: [
        providers.SearchHit("https://www.saferate.com/", "SafeRate", "SafeRate home"),
    ])
    assert live.verify_domain(unverified).domain == "saferate.com"
    monkeypatch.setattr(live, "search_hits", lambda *args, **kwargs: [])
    assert live.verify_domain(unverified) is None


def test_one_malformed_classification_keeps_the_rest(monkeypatch):
    rows = [
        {"evidence_id": "known", "category": "ai_launch", "quote": "launched its AI product"},
        {"evidence_id": "known", "category": "ai_launch", "quote": "x" * 500},
    ]
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {
        "choices": [{"message": {"content": json.dumps({"classifications": rows})}}],
    })
    evidence = Evidence(
        id="known", title="News", url="https://company.example/news",
        excerpt="The company launched its AI product this week.",
        retrieved_at="2026-12-07", source_type="Public webpage", origin="Test",
    )
    classifier = providers.OpenAIClassifier("https://provider.example", "demo-key", "model")
    assert len(classifier.classify([evidence], {"ai_launch": "meaning"})) == 1


# ---- A provider that fails -----------------------------------------------------------------------

REAL_CLIENT = httpx.Client


def answering(monkeypatch, status, body=None):
    monkeypatch.setattr(providers.httpx, "Client", lambda **options: REAL_CLIENT(transport=httpx.MockTransport(lambda request: httpx.Response(status, json=body or {}))))


class Picker:
    """A model that finds these companies, or fails."""

    def __init__(self, result):
        self.result = result

    def extract_companies(self, hits, campaign, seller=None):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.parametrize("result,says", [(providers.ProviderError("The key was refused."), "The key was refused."), ([], "no company that fits")])
def test_a_model_that_picks_nothing_is_not_replaced_by_a_guess(monkeypatch, result, says):
    live = providers.LiveResearch(tavily_key="k", model=Picker(result))
    monkeypatch.setattr(live, "search_hits", lambda *args, **kwargs: hits())
    with pytest.raises(providers.ProviderError, match=says):
        live.discover(Campaign(name="Live", id="live", created_at="2026-12-07", mode="live", industry="Health"))


def test_without_a_model_the_hosts_are_still_offered(monkeypatch):
    live = providers.LiveResearch(tavily_key="k")
    monkeypatch.setattr(live, "search_hits", lambda *args, **kwargs: hits())
    found = live.discover(Campaign(name="Live", id="live", created_at="2026-12-07", mode="live", industry="Health"))
    assert [item.domain for item in found] == ["acmehealth.example"] and "Verify" in found[0].reason


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_named(monkeypatch, status):
    answering(monkeypatch, status, {"error": {"message": "sk-secret has expired"}})
    with pytest.raises(providers.ProviderError, match="refused this server's key") as raised:
        providers._provider_post("https://x.example", "sk-secret", {"model": "m"}, "Model provider")
    assert "sk-secret" not in str(raised.value)


def test_failures_in_a_row_are_counted_for_each_provider(monkeypatch):
    answering(monkeypatch, 401)
    for _ in range(3):
        with pytest.raises(providers.ProviderError):
            providers._provider_post("https://x.example", "k", {"model": "m"}, "Model provider")
    assert providers.OUTCOMES["Model provider"].failed_in_a_row == 3 and "Search provider" not in providers.OUTCOMES
    answering(monkeypatch, 200)
    providers._provider_post("https://x.example", "k", {"model": "m"}, "Model provider")
    assert providers.OUTCOMES["Model provider"].failed_in_a_row == 0


@pytest.mark.parametrize("status,says", [(200, ""), (401, "refused this server's key"), (404, "does not offer the model m"), (500, "HTTP 500")])
def test_a_key_can_be_checked_for_free(monkeypatch, status, says):
    answering(monkeypatch, status)
    found = providers.model_problem("https://x.example/v1", "k", "m")
    assert says in found and bool(found) == bool(says)
