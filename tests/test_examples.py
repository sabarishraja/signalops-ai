"""The integration examples must accept what SignalOps actually sends, and nothing else."""

import importlib.util
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from signalops import notify
from tests.test_api import accounts, campaign_run, checked

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "webhook"


@pytest.fixture
def signed(client, monkeypatch):
    """A real draft.approved request body and signature, captured from the webhook sender."""
    top = accounts(client, campaign_run(client))[0]
    account = checked(client.get(f"/api/accounts/{top['id']}"))
    from signalops.main import app

    full = app.state.workflow.store.account(account["id"])
    sent = {}

    def capture(url, content=None, headers=None, timeout=None):
        sent.update(body=content, signature=headers["X-SignalOps-Signature"])
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(notify.httpx, "post", capture)
    notify.Webhook(url="https://hooks.example.com/in", secret="s3cret").send(notify.draft_event(full, full.drafts[0]))
    return sent


def load_receiver():
    spec = importlib.util.spec_from_file_location("receiver", EXAMPLES / "receiver.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_python_receiver_accepts_real_signatures_only(signed):
    receiver = load_receiver()
    assert receiver.verify(signed["body"], signed["signature"], "s3cret")
    assert not receiver.verify(signed["body"] + b" ", signed["signature"], "s3cret")
    assert not receiver.verify(signed["body"], signed["signature"], "wrong")
    assert not receiver.verify(signed["body"], None, "s3cret")


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_javascript_verifier_accepts_real_signatures_only(signed, tmp_path):
    body = tmp_path / "body.json"
    body.write_bytes(signed["body"])

    def run(header, secret):
        return subprocess.run(
            ["node", str(EXAMPLES / "verify.js"), str(body), header, secret],
            capture_output=True, text=True, check=True, timeout=30,
        ).stdout

    assert run(signed["signature"], "s3cret") == "valid"
    assert run(signed["signature"], "wrong") == "invalid"
    assert run("sha256=" + "0" * 64, "s3cret") == "invalid"
