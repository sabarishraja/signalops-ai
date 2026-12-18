import json

import pytest

from signalops import agents, providers
from signalops.models import Account, Campaign, Recommendation
from signalops.sellers import load_sellers

LEGACY_PRODUCTS = [
    ("gateway", "Kong Gateway", "https://developer.konghq.com/gateway/"),
    ("ai-gateway", "Kong AI Gateway", "https://developer.konghq.com/ai-gateway/"),
    ("konnect", "Kong Konnect", "https://developer.konghq.com/konnect/"),
    ("mesh", "Kong Mesh", "https://developer.konghq.com/mesh/"),
]


def test_kong_profile_matches_legacy_catalog():
    kong = load_sellers()["kong"]
    assert [(p.id, p.name, p.url) for p in kong.products] == LEGACY_PRODUCTS
    gateway = kong.products[0]
    assert gateway.categories == ["api_expansion", "developer_platform", "platform_hiring", "modernization", "microservices"]
    assert gateway.question == "How do teams publish APIs and enforce shared policies today?"
    assert [p.role for p in gateway.personas] == ["API Platform Lead", "Director of Platform Engineering"]


def test_kong_discovery_queries_are_unchanged():
    kong = load_sellers()["kong"]
    campaign = Campaign(name="Live", id="live", created_at="2026-12-07", mode="live", industry="fintech")
    assert providers.LiveResearch.discovery_queries(campaign, kong) == [
        "fintech companies announce launch of generative AI features or AI agents",
        "fintech companies engineering blog AI, APIs and platform engineering platform modernization",
        "fintech companies expanding public API developer platform partners",
        "fintech companies CTO cloud migration microservices Kubernetes modernization",
        "fintech companies hiring platform engineers AI engineers 2026",
    ]


def test_kong_extraction_prompt_is_unchanged(monkeypatch):
    sent = {}

    def fake_post(url, key, payload, service, timeout=0):
        sent["system"] = payload["messages"][0]["content"]
        return {"choices": [{"message": {"content": json.dumps({"companies": []})}}]}

    monkeypatch.setattr(providers, "_provider_post", fake_post)
    classifier = providers.OpenAIClassifier("https://provider.example", "demo-key", "model")
    campaign = Campaign(name="Live", id="live", created_at="2026-12-07")
    classifier.extract_companies([providers.SearchHit("https://a.example/", "t", "c")], campaign, load_sellers()["kong"])
    assert "hyperscale cloud providers, and API gateway vendors such as Kong." in sent["system"]


def test_konghq_excluded_only_for_kong():
    kong = load_sellers()["kong"]
    assert providers.is_non_account("konghq.com", kong.exclude_domains)
    assert providers.is_non_account("docs.konghq.com", kong.exclude_domains)
    assert not providers.is_non_account("konghq.com")


def test_lumen_profile_maps_to_known_signal_types():
    lumen = load_sellers()["lumen"]
    assert "fictional" in lumen.name.casefold()
    assert lumen.discovery_queries and lumen.discovery_topics
    for product in lumen.products:
        assert set(product.categories) <= set(agents.RULES)
        assert product.personas


def test_extra_seller_dir_and_duplicate_ids(tmp_path):
    kong = json.loads(next(p for p in (providers.HERE / "sellers").glob("kong.json")).read_text(encoding="utf-8"))
    extra = dict(kong, id="acme", name="Acme")
    (tmp_path / "acme.json").write_text(json.dumps(extra), encoding="utf-8")
    assert "acme" in load_sellers(tmp_path)
    (tmp_path / "dupe.json").write_text(json.dumps(kong), encoding="utf-8")
    with pytest.raises(ValueError, match="kong"):
        load_sellers(tmp_path)


def test_persona_fallback_uses_first_product():
    products = load_sellers()["kong"].products
    account = Account.model_construct(
        recommendations=[Recommendation(
            product="Other", product_id="unknown", url="https://a.example/", signal_ids=["s1"], problem="p", value="v",
            confidence="Medium", questions=["Q?"], disqualifiers=[],
        )],
    )
    roles = [persona.role for persona in agents.recommend_personas(account, products)]
    assert roles == ["API Platform Lead", "Director of Platform Engineering"]


def test_unknown_seller_profile_is_rejected(client):
    response = client.post("/api/campaigns", json={"name": "X", "seller_profile": "nope"})
    assert response.status_code == 422
    assert "seller profile" in response.text


def test_settings_lists_seller_profiles(client):
    settings = client.get("/api/settings").json()
    assert {item["id"] for item in settings["sellers"]} >= {"kong", "lumen"}
    assert [item["id"] for item in settings["products"]] == [row[0] for row in LEGACY_PRODUCTS]


def test_bad_discovery_template_fails_at_startup(tmp_path):
    kong = json.loads((providers.HERE / "sellers" / "kong.json").read_text(encoding="utf-8"))
    broken = dict(kong, id="broken", name="Broken", discovery_queries=["{who}{where} hiring in {industry}"])
    (tmp_path / "broken.json").write_text(json.dumps(broken), encoding="utf-8")
    with pytest.raises(ValueError, match="industry"):
        load_sellers(tmp_path)
