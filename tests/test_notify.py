import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from signalops import notify
from tests.test_api import accounts, campaign_run, checked


class Recorder:
    def __init__(self, fail=0):
        self.calls = []
        self.fail = fail

    def __call__(self, url, content=None, headers=None, timeout=None):
        self.calls.append({"url": url, "body": json.loads(content), "headers": headers})
        if self.fail:
            self.fail -= 1
            raise httpx.ConnectError("down")
        return httpx.Response(200, request=httpx.Request("POST", url))


@pytest.fixture
def hooked(tmp_path, monkeypatch):
    def make(url="https://hooks.example.com/in", secret="s3cret", fail=0):
        monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "hook.sqlite3"))
        for key in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY"):
            monkeypatch.setenv(key, "")
        monkeypatch.setenv("SIGNALOPS_WEBHOOK_URL", url)
        monkeypatch.setenv("SIGNALOPS_WEBHOOK_SECRET", secret)
        recorder = Recorder(fail)
        monkeypatch.setattr(notify.httpx, "post", recorder)
        from signalops.main import app

        return TestClient(app), recorder
    return make


def approve_top(client):
    campaign_id = campaign_run(client)
    top = accounts(client, campaign_id)[0]
    draft = checked(client.get(f"/api/accounts/{top['id']}"))["drafts"][0]
    return checked(client.post(f"/api/drafts/{draft['id']}/approve")), top


def test_approval_posts_signed_event_with_sources(hooked):
    client, recorder = hooked()
    with client:
        draft, top = approve_top(client)
    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    body = call["body"]
    assert body["event"] == "draft.approved"
    assert body["account"]["domain"] == top["domain"]
    assert body["draft"]["body"] == draft["body"]
    assert body["draft"]["sources"] and body["draft"]["sources"][0]["url"].startswith("https://")
    assert body["draft"]["lines_traced"] <= body["draft"]["claim_lines"]
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    expected = "sha256=" + hmac.new(b"s3cret", raw, hashlib.sha256).hexdigest()
    assert call["headers"]["X-SignalOps-Signature"] == expected


def test_reapproval_does_not_post_twice(hooked):
    client, recorder = hooked()
    with client:
        draft, _ = approve_top(client)
        checked(client.post(f"/api/drafts/{draft['id']}/approve"))
    assert len(recorder.calls) == 1


def test_slack_urls_get_a_text_message(hooked):
    client, recorder = hooked(url="https://hooks.slack.com/services/T/B/X")
    with client:
        approve_top(client)
    assert set(recorder.calls[0]["body"]) == {"text"}
    assert "approved" in recorder.calls[0]["body"]["text"]


def test_failed_delivery_retries_once_and_never_blocks_approval(hooked):
    client, recorder = hooked(fail=5)
    with client:
        draft, _ = approve_top(client)
        status = checked(client.get("/api/settings"))["webhook"]
    assert draft["status"] == "approved"
    assert len(recorder.calls) == 2
    assert status["configured"] is True and status["last_status"] == "failed" and status["last_at"]


def test_test_endpoint_and_settings_status(hooked):
    client, recorder = hooked()
    with client:
        checked(client.post("/api/integrations/webhook/test"))
        status = checked(client.get("/api/settings"))["webhook"]
    assert recorder.calls[0]["body"]["event"] == "test"
    assert status["last_status"] == "delivered"


def test_webhook_disabled_in_public_mode(hooked, monkeypatch):
    monkeypatch.setenv("SIGNALOPS_PUBLIC", "1")
    monkeypatch.setenv("SIGNALOPS_HASH_SALT", "x")
    client, recorder = hooked()
    with client:
        assert client.post("/api/integrations/webhook/test").status_code == 404
        approve_top(client)
        assert checked(client.get("/api/settings"))["webhook"]["configured"] is False
    assert recorder.calls == []


def test_webhook_must_be_https(monkeypatch):
    monkeypatch.setenv("SIGNALOPS_WEBHOOK_URL", "http://hooks.example.com/in")
    with pytest.raises(ValueError, match="https"):
        notify.Webhook.from_env()


def test_events_name_the_client_workspace(hooked, monkeypatch):
    from cryptography.fernet import Fernet

    from signalops import integrations
    from signalops.providers import parse_public_url

    monkeypatch.setenv("SIGNALOPS_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(integrations, "resolve_public_url", parse_public_url)  # No DNS in tests.
    client, recorder = hooked()
    monkeypatch.setattr(notify, "post_public", lambda url, raw, headers, timeout: recorder(url, content=raw, headers=headers, timeout=timeout).status_code)
    with client:
        approve_top(client)
        workspace = checked(client.post("/api/workspaces", json={"name": "Acme Corp"}))
        header = {"X-SignalOps-Workspace": workspace["id"]}
        campaign = checked(client.post("/api/campaigns", json={"name": "Acme run", "account_limit": 1}, headers=header))
        checked(client.post(f"/api/campaigns/{campaign['id']}/run", headers=header))
        account = checked(client.get("/api/accounts", headers=header))[0]
        draft = checked(client.get(f"/api/accounts/{account['id']}", headers=header))["drafts"][0]
        # A client workspace has no webhook until it gets its own: the server's is the default workspace's.
        checked(client.post(f"/api/drafts/{draft['id']}/approve", headers=header))
        assert len(recorder.calls) == 1
        checked(client.put(f"/api/workspaces/{workspace['id']}/integrations",
                           json={"webhook_url": "https://hooks.example.com/acme"}))
        checked(client.patch(f"/api/drafts/{draft['id']}", json={"body": draft["body"] + " Thanks."}, headers=header))
        checked(client.post(f"/api/drafts/{draft['id']}/approve", headers=header))
    assert recorder.calls[0]["body"]["workspace"] == {"id": "default", "name": "My workspace"}
    assert recorder.calls[-1]["url"] == "https://hooks.example.com/acme"
    assert recorder.calls[-1]["body"]["workspace"] == {"id": workspace["id"], "name": "Acme Corp"}
    assert "· Acme Corp" in notify.slack_text(recorder.calls[-1]["body"])
