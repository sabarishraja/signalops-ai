"""Editing and deleting generated seller profiles."""

from tests.test_profiles import FakeModel


def built(client, app, headers=None):
    app.state.workflow.model = FakeModel()
    response = client.post("/api/sellers/generate", json={"website": "acme.example.com"}, headers=headers or {})
    assert response.status_code == 201, response.text
    return response.json()


def edit_body(profile, **changes):
    body = {key: profile[key] for key in ("name", "description", "discovery_topics", "competitor_hint")}
    body["products"] = [
        {key: item[key] for key in ("id", "name", "description", "problem", "value", "question", "disqualifier",
                                    "categories", "personas")}
        for item in profile["products"]
    ]
    body.update(changes)
    return body


def test_edit_updates_fields_and_rebuilds_queries(make_client):
    client, app = make_client()
    with client:
        profile = built(client, app)
        body = edit_body(profile, description="  Acme sells   compliance tooling.  ")
        body["products"][0]["categories"] = ["compliance", "funding"]
        body["products"][0]["question"] = "How do you collect audit evidence today?"
        response = client.put(f"/api/sellers/{profile['id']}", json=body)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["description"] == "Acme sells compliance tooling."
        assert saved["products"][0]["categories"] == ["compliance", "funding"]
        assert saved["products"][0]["url"] == profile["products"][0]["url"]  # The source page is kept.
        assert saved["edited_at"]
        assert "SOC 2" in saved["discovery_queries"][0]
        stored = app.state.workflow.store.seller_profile(profile["id"])[0]
        assert stored.products[0].question == "How do you collect audit evidence today?"


def test_edit_can_remove_a_product_but_not_add_one(make_client):
    client, app = make_client()
    with client:
        profile = built(client, app)
        assert len(profile["products"]) == 2
        body = edit_body(profile)
        body["products"] = body["products"][:1]
        assert client.put(f"/api/sellers/{profile['id']}", json=body).status_code == 200
        body["products"][0]["id"] = "invented-product"
        response = client.put(f"/api/sellers/{profile['id']}", json=body)
        assert response.status_code == 422
        assert "invented-product" in response.json()["detail"]
        body["products"] = []
        assert client.put(f"/api/sellers/{profile['id']}", json=body).status_code == 422


def test_edit_rejects_unknown_categories_and_sanitizes_search_phrases(make_client):
    client, app = make_client()
    with client:
        profile = built(client, app)
        body = edit_body(profile)
        body["products"][0]["categories"] = ["made_up"]
        assert client.put(f"/api/sellers/{profile['id']}", json=body).status_code == 422
        body = edit_body(profile, discovery_topics="compliance {who} <script>alert(1)</script>")
        saved = client.put(f"/api/sellers/{profile['id']}", json=body).json()
        assert "{" not in saved["discovery_topics"] and "<" not in saved["discovery_topics"]


def test_built_in_profiles_are_not_editable(make_client):
    client, app = make_client()
    with client:
        profile = built(client, app)
        body = edit_body(profile)
        assert client.put("/api/sellers/kong", json=body).status_code == 404
        assert client.delete("/api/sellers/kong").status_code == 404


def test_public_visitors_edit_only_their_own_profiles(make_client):
    client, app = make_client(public_mode=True)
    mine, theirs = {"X-Forwarded-For": "203.0.113.7"}, {"X-Forwarded-For": "198.51.100.9"}
    with client:
        profile = built(client, app, mine)
        body = edit_body(profile, name="Hijacked")
        assert client.put(f"/api/sellers/{profile['id']}", json=body, headers=theirs).status_code == 404
        assert client.delete(f"/api/sellers/{profile['id']}", headers=theirs).status_code == 404
        assert client.put(f"/api/sellers/{profile['id']}", json=edit_body(profile, name="Acme Co"), headers=mine).status_code == 200
        # Editing is free: it spends no live run.
        assert client.get("/api/public", headers=mine).json()["live_runs_left"] == 2


def test_delete_refuses_profiles_in_use(make_client):
    client, app = make_client()
    with client:
        profile = built(client, app)
        campaign = client.post("/api/campaigns", json={
            "name": "Uses it", "mode": "demo", "seller_profile": profile["id"], "account_limit": 2,
        })
        assert campaign.status_code == 201
        response = client.delete(f"/api/sellers/{profile['id']}")
        assert response.status_code == 409
        assert "1 campaign" in response.json()["detail"]
        unused = built(client, app)
        assert client.delete(f"/api/sellers/{unused['id']}").status_code == 204
        assert app.state.workflow.store.seller_profile(unused["id"]) is None


def test_edit_waits_for_running_campaigns(make_client):
    client, app = make_client()
    with client:
        profile = built(client, app)
        campaign = client.post("/api/campaigns", json={
            "name": "Uses it", "mode": "demo", "seller_profile": profile["id"], "account_limit": 2,
        }).json()
        workflow = app.state.workflow
        workflow.enqueue(campaign["id"])  # Queued, not executed: the profile is in use by an active run.
        response = client.put(f"/api/sellers/{profile['id']}", json=edit_body(profile))
        assert response.status_code == 409


def test_settings_lists_signal_types():
    from signalops.agents import RULES
    from signalops.main import signal_types

    types = signal_types()
    assert [item["key"] for item in types] == list(RULES)
    assert {item["kind"] for item in types} == {"technical", "timing"}
