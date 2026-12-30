"""Helpers for tests that sign people in: a fake mail server and one HTTP client per person."""

import re
from email.message import EmailMessage

from fastapi.testclient import TestClient

OWNER = "owner@agency.example"
ORIGIN = "https://localhost"


class FakeSMTP:
    """Stands in for smtplib.SMTP and keeps what would have been sent."""

    sent: list[EmailMessage] = []
    broken = False

    def __init__(self, host, port, timeout=None):
        if FakeSMTP.broken:
            raise OSError("mail server is down")
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def starttls(self, context=None):
        self.secure = True

    def login(self, user, password):
        assert self.secure

    def send_message(self, message):
        FakeSMTP.sent.append(message)


def accounts_env(monkeypatch, tmp_path, **extra):
    values = {
        "SIGNALOPS_DB": str(tmp_path / "accounts.sqlite3"), "SIGNALOPS_ACCOUNTS": "1", "SIGNALOPS_BASE_URL": ORIGIN,
        "SIGNALOPS_OWNER_EMAIL": OWNER, "SIGNALOPS_SIGNUPS": "", "SIGNALOPS_SMTP_HOST": "mail.example",
        "SIGNALOPS_SMTP_FROM": "SignalOps <hello@agency.example>", "SIGNALOPS_PUBLIC": "", "SIGNALOPS_WEBHOOK_URL": "",
        "SIGNALOPS_SECRET_KEY": "", **extra,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    FakeSMTP.sent, FakeSMTP.broken = [], False
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)


def person():
    """A browser of its own: cookies are not shared with other people."""
    from signalops.main import app

    return TestClient(app, base_url=ORIGIN)


def mail_to(email):
    return [item for item in FakeSMTP.sent if item["To"] == email]


def token_in(message):
    return re.search(r"/signin#token=([\w-]+)", message.get_content()).group(1)


def ask(client, email):
    return client.post("/api/auth/request", json={"email": email})


def sign_in(email, client=None):
    client = client or person()
    assert ask(client, email).status_code == 202
    response = client.post("/api/auth/verify", json={"token": token_in(mail_to(email)[-1])})
    assert response.status_code == 200, response.text
    return client


def invite(owner, email, role="member", workspace="default"):
    return owner.post(f"/api/workspaces/{workspace}/invitations", json={"email": email, "role": role})


def join(owner, email, role="member", workspace="default"):
    assert invite(owner, email, role, workspace).status_code == 201
    client = person()
    assert client.post("/api/auth/verify", json={"token": token_in(mail_to(email)[-1])}).status_code == 200
    return client


def service_env(monkeypatch, tmp_path, **extra):
    """SignalOps as a service: companies register, and OWNER runs it."""
    accounts_env(monkeypatch, tmp_path, SIGNALOPS_SIGNUPS="company", **extra)


DETAILS = {"industry": "Software", "size": "11-50", "country": "Portugal", "name": "Ana Silva", "job_title": "Managing Director", "confirmed": True}


def register(email, company="Acme", website="acme.example", name="Ana Silva", client=None, **details):
    client = client or person()
    body = DETAILS | {"company": company, "website": website, "name": name, "email": email} | details
    answer = client.post("/api/auth/register", json=body)
    assert answer.status_code == 202, answer.text
    response = client.post("/api/auth/verify", json={"token": token_in(mail_to(email)[-1])})
    assert response.status_code == 200, response.text
    return client
