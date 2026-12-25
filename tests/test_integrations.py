"""Per-workspace integrations: each client's webhook and HubSpot token, stored encrypted, never returned."""

import sqlite3

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from signalops import crm, integrations, notify
from signalops.providers import parse_public_url
from signalops.models import Alert, CrmSync
from tests.test_api import checked
from tests.test_notify import Recorder

KEY = Fernet.generate_key().decode()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    def make(key=KEY, env_url="https://hooks.example.com/agency", env_token=""):
        monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "integrations.sqlite3"))
        monkeypatch.setenv("SIGNALOPS_SECRET_KEY", key)
        monkeypatch.setenv("SIGNALOPS_WEBHOOK_URL", env_url)
        monkeypatch.setenv("SIGNALOPS_WEBHOOK_SECRET", "")
        monkeypatch.setenv("HUBSPOT_TOKEN", env_token)
        recorder = Recorder()
        monkeypatch.setattr(notify.httpx, "post", recorder)
        # No DNS in tests: check the URL's form (literal addresses, blocked suffixes) without resolving it.
        monkeypatch.setattr(integrations, "resolve_public_url", parse_public_url)
        monkeypatch.setattr(notify, "post_public", lambda url, raw, headers, timeout: recorder(url, content=raw, headers=headers, timeout=timeout).status_code)
        monkeypatch.delenv("SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS", raising=False)
        from signalops.main import app

        return TestClient(app), recorder, tmp_path / "integrations.sqlite3"
    return make


def workspace(client, name="Acme Corp"):
    return checked(client.post("/api/workspaces", json={"name": name}))


def approve_one(client, headers=None):
    campaign = checked(client.post("/api/campaigns", json={"name": "Run", "account_limit": 1}, headers=headers))
    checked(client.post(f"/api/campaigns/{campaign['id']}/run", headers=headers))
    account = checked(client.get(f"/api/accounts?campaign_id={campaign['id']}", headers=headers))[0]
    draft = checked(client.get(f"/api/accounts/{account['id']}", headers=headers))["drafts"][0]
    return checked(client.post(f"/api/drafts/{draft['id']}/approve", headers=headers))


def test_each_workspace_posts_to_its_own_webhook(setup):
    client, recorder, _ = setup()
    with client:
        acme = workspace(client)
        header = {"X-SignalOps-Workspace": acme["id"]}
        checked(client.put(f"/api/workspaces/{acme['id']}/integrations",
                           json={"webhook_url": "https://hooks.example.com/acme", "webhook_secret": "acme-secret"}))
        approve_one(client, header)
        approve_one(client)
    assert [call["url"] for call in recorder.calls] == ["https://hooks.example.com/acme", "https://hooks.example.com/agency"]
    assert "X-SignalOps-Signature" in recorder.calls[0]["headers"]
    assert "X-SignalOps-Signature" not in recorder.calls[1]["headers"]


def test_client_workspace_never_falls_back_to_the_servers_integrations(setup):
    client, recorder, _ = setup(env_token="pat-agency")
    with client:
        acme = workspace(client)
        header = {"X-SignalOps-Workspace": acme["id"]}
        settings = checked(client.get("/api/settings", headers=header))
        assert settings["webhook"]["configured"] is False and settings["crm"]["configured"] is False
        approve_one(client, header)
        assert client.post("/api/integrations/webhook/test", headers=header).status_code == 404
        default = checked(client.get("/api/settings"))
        assert default["webhook"]["source"] == "environment" and default["crm"]["source"] == "environment"
    assert recorder.calls == []


def test_secrets_are_encrypted_and_never_returned(setup):
    client, _, database = setup()
    with client:
        acme = workspace(client)
        status = checked(client.put(f"/api/workspaces/{acme['id']}/integrations", json={
            "webhook_url": "https://hooks.example.com/acme-private-path", "webhook_secret": "s3cret-value",
            "hubspot_token": "pat-na1-very-secret",
        }))
        listed = client.get(f"/api/workspaces/{acme['id']}/integrations").text
        settings = client.get("/api/settings", headers={"X-SignalOps-Workspace": acme["id"]}).text
    assert status["webhook"] == {**status["webhook"], "configured": True, "host": "hooks.example.com", "signed": True,
                                 "source": "workspace"}
    assert status["hubspot"]["configured"] is True and status["hubspot"]["source"] == "workspace"
    for text in (listed, settings, str(status)):
        for secret in ("acme-private-path", "s3cret-value", "pat-na1-very-secret"):
            assert secret not in text
    raw = " ".join(row[0] for row in sqlite3.connect(database).execute("SELECT sealed FROM workspace_integrations"))
    for secret in ("acme-private-path", "s3cret-value", "pat-na1-very-secret"):
        assert secret not in raw


def test_omitted_keeps_and_empty_clears(setup):
    client, _, _ = setup()
    with client:
        acme = workspace(client)
        url = f"/api/workspaces/{acme['id']}/integrations"
        checked(client.put(url, json={"webhook_url": "https://hooks.example.com/a", "hubspot_token": "pat-1"}))
        kept = checked(client.put(url, json={"webhook_secret": "added"}))
        assert kept["webhook"]["configured"] and kept["webhook"]["signed"] and kept["hubspot"]["configured"]
        cleared = checked(client.put(url, json={"hubspot_token": ""}))
        assert cleared["hubspot"]["configured"] is False and cleared["webhook"]["configured"] is True
        assert client.put(url, json={"webhook_url": "http://insecure.example.com"}).status_code == 422
        assert client.put("/api/workspaces/missing/integrations", json={}).status_code == 404


def test_default_workspace_can_override_one_field(setup):
    client, recorder, _ = setup()
    with client:
        checked(client.put("/api/workspaces/default/integrations", json={"webhook_url": "https://hooks.example.com/mine"}))
        approve_one(client)
        checked(client.put("/api/workspaces/default/integrations", json={"webhook_url": ""}))
        approve_one(client)
    assert [call["url"] for call in recorder.calls] == ["https://hooks.example.com/mine", "https://hooks.example.com/agency"]


def test_without_a_key_nothing_is_stored(setup):
    client, _, _ = setup(key="")
    with client:
        acme = workspace(client)
        assert checked(client.get("/api/settings"))["integrations_can_store"] is False
        refused = client.put(f"/api/workspaces/{acme['id']}/integrations", json={"webhook_url": "https://hooks.example.com/a"})
        assert refused.status_code == 503
        assert "SIGNALOPS_SECRET_KEY" in refused.json()["detail"]


def test_bad_key_stops_startup(setup):
    client, _, _ = setup(key="not-a-fernet-key")
    with pytest.raises(RuntimeError, match="SIGNALOPS_SECRET_KEY"):
        with client:
            pass


def test_hubspot_sync_uses_the_workspaces_token(setup, monkeypatch):
    client, _, _ = setup()
    used = []

    def fake_sync(self, account, draft, company_id=None):
        used.append(self.token)
        return CrmSync(draft_id=draft.id, version=draft.version, account_id=account.id, company_id="1", note_id="2",
                       company_created=False, synced_at="2026-12-21T00:00:00+00:00")

    monkeypatch.setattr(crm.HubSpot, "sync", fake_sync)
    with client:
        acme = workspace(client)
        header = {"X-SignalOps-Workspace": acme["id"]}
        checked(client.put(f"/api/workspaces/{acme['id']}/integrations", json={"hubspot_token": "pat-acme"}))
        draft = approve_one(client, header)
        response = client.post(f"/api/drafts/{draft['id']}/crm", headers=header)
        assert response.status_code == 200, response.text
        assert client.post(f"/api/drafts/{draft['id']}/crm").status_code == 404  # Other workspace: absent.
    assert used and set(used) == {"pat-acme"}


def test_deleting_a_workspace_deletes_its_tokens(setup):
    client, _, database = setup()
    with client:
        acme = workspace(client)
        checked(client.put(f"/api/workspaces/{acme['id']}/integrations", json={"hubspot_token": "pat-acme"}))
        assert client.delete(f"/api/workspaces/{acme['id']}").status_code == 204
    assert sqlite3.connect(database).execute("SELECT COUNT(*) FROM workspace_integrations").fetchone()[0] == 0


def test_monitoring_alerts_go_to_the_campaigns_workspace(setup):
    client, recorder, _ = setup()
    with client:
        from signalops.main import app

        acme = workspace(client)
        checked(client.put(f"/api/workspaces/{acme['id']}/integrations", json={"webhook_url": "https://hooks.example.com/acme"}))
        header = {"X-SignalOps-Workspace": acme["id"]}
        campaign = checked(client.post("/api/campaigns", json={"name": "Watched", "account_limit": 6}, headers=header))
        workflow = app.state.workflow
        alert = Alert(id="a1", campaign_id=campaign["id"], run_id="r1", account_id="acc", account_name="Acme",
                      account_domain="acme.example", signal_id="s1", kind="new_signal", category="Funding round",
                      explanation="New.", evidence_ids=["e1"], created_at="2026-12-21T00:00:00+00:00")
        workflow.on_alerts(workflow.store.campaign(campaign["id"]), [alert])
    assert [call["url"] for call in recorder.calls] == ["https://hooks.example.com/acme"]
    assert recorder.calls[0]["body"]["workspace"]["name"] == "Acme Corp"


def test_public_mode_has_no_integrations(setup, monkeypatch):
    monkeypatch.setenv("SIGNALOPS_PUBLIC", "1")
    monkeypatch.setenv("SIGNALOPS_HASH_SALT", "salt")
    client, recorder, _ = setup()
    with client:
        assert client.get("/api/workspaces/default/integrations").status_code == 403
        assert client.put("/api/workspaces/default/integrations", json={"webhook_url": "https://x.example"}).status_code == 403
        assert checked(client.get("/api/settings"))["webhook"]["configured"] is False
    assert recorder.calls == []


def test_a_rotated_key_leaves_the_workspace_usable_and_repairable(setup, monkeypatch):
    client, recorder, _ = setup()
    with client:
        acme = workspace(client)
        checked(client.put(f"/api/workspaces/{acme['id']}/integrations", json={"webhook_url": "https://hooks.example.com/acme"}))
    monkeypatch.setenv("SIGNALOPS_SECRET_KEY", Fernet.generate_key().decode())  # Rotated without re-entering.
    from signalops.main import app

    with TestClient(app) as rotated:
        header = {"X-SignalOps-Workspace": acme["id"]}
        settings = checked(rotated.get("/api/settings", headers=header))
        assert settings["integrations_need_reentry"] is True and settings["webhook"]["configured"] is False
        approve_one(rotated, header)  # Approval works; nothing is sent while the values are unreadable.
        repaired = checked(rotated.put(f"/api/workspaces/{acme['id']}/integrations",
                                       json={"webhook_url": "https://hooks.example.com/acme-new"}))
        assert repaired["needs_reentry"] is False and repaired["webhook"]["configured"] is True
    assert recorder.calls == []


def test_saved_webhooks_must_reach_a_public_address(setup, monkeypatch):
    client, _, _ = setup()
    with client:
        acme = workspace(client)
        url = f"/api/workspaces/{acme['id']}/integrations"
        for target in ("https://127.0.0.1/hook", "https://169.254.169.254/latest", "https://10.0.0.5/x",
                       "https://n8n.internal/webhook", "https://hooks.example.com:8443/x"):
            refused = client.put(url, json={"webhook_url": target})
            assert refused.status_code == 422, target
            assert "public https address" in refused.json()["detail"]
        monkeypatch.setenv("SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS", "1")
        assert client.put(url, json={"webhook_url": "https://n8n.internal/webhook"}).status_code == 200


def test_rejected_values_are_not_echoed(setup):
    client, _, _ = setup()
    with client:
        acme = workspace(client)
        token = "pat-" + "x" * 300
        refused = client.put(f"/api/workspaces/{acme['id']}/integrations", json={"hubspot_token": token})
    assert refused.status_code == 422
    assert "pat-xxx" not in refused.text
    assert refused.json()["detail"][0]["loc"][-1] == "hubspot_token"


def test_default_workspace_can_sign_the_servers_webhook(setup):
    client, recorder, _ = setup()
    with client:
        status = checked(client.put("/api/workspaces/default/integrations", json={"webhook_secret": "mine"}))
        assert status["webhook"]["source"] == "environment" and status["webhook"]["secret_source"] == "workspace"
        assert status["webhook"]["signed"] is True
        approve_one(client)
    assert recorder.calls[0]["url"] == "https://hooks.example.com/agency"
    assert "X-SignalOps-Signature" in recorder.calls[0]["headers"]


def test_company_ids_are_reused_only_in_the_same_hubspot_account(setup, monkeypatch):
    client, _, _ = setup(env_token="pat-agency")
    calls = []

    def fake_sync(self, account, draft, company_id=None):
        calls.append((self.token, company_id))
        return CrmSync(draft_id=draft.id, version=draft.version, account_id=account.id,
                       company_id="company-for-" + self.token, note_id="n", company_created=company_id is None,
                       synced_at="2026-12-21T00:00:00+00:00")

    monkeypatch.setattr(crm.HubSpot, "sync", fake_sync)
    with client:
        campaign = checked(client.post("/api/campaigns", json={"name": "Run", "account_limit": 1, "mode": "demo"}))
        checked(client.post(f"/api/campaigns/{campaign['id']}/run"))
        account = checked(client.get(f"/api/accounts?campaign_id={campaign['id']}"))[0]
        drafts = checked(client.get(f"/api/accounts/{account['id']}"))["drafts"]
        from signalops.main import app, send_to_crm

        workflow = app.state.workflow
        integ = app.state.integrations
        record = workflow.store.account(account["id"])
        first, second, third = (next(d for d in record.drafts if d.id == item["id"]) for item in drafts[:3])
        send_to_crm(integ.hubspot("default"), workflow, record, first, True)
        send_to_crm(integ.hubspot("default"), workflow, record, second, True)
        checked(client.put("/api/workspaces/default/integrations", json={"hubspot_token": "pat-other"}))
        send_to_crm(integ.hubspot("default"), workflow, record, third, False)
    assert calls == [("pat-agency", None), ("pat-agency", "company-for-pat-agency"), ("pat-other", None)]
