"""The preflight check, and what a server left over from the public demo cleans up."""

import smtplib

import pytest
from cryptography.fernet import Fernet

from signalops import check
from tests.people import OWNER, FakeSMTP, register, service_env
from tests.test_companies import ANA, campaign, profile

KEY = Fernet.generate_key().decode()


@pytest.fixture
def ready(monkeypatch, tmp_path):
    service_env(monkeypatch, tmp_path, SIGNALOPS_SECRET_KEY=KEY, SIGNALOPS_BASE_URL="https://signalops.example", SIGNALOPS_ALLOWED_HOSTS="signalops.example",
                SIGNALOPS_SUPPORT_EMAIL="help@signalops.example", SIGNALOPS_SMTP_USER="u", SIGNALOPS_SMTP_PASSWORD="hunter2-secret", FLY_APP_NAME="",
                SIGNALOPS_TRUST_PROXY="")
    monkeypatch.setattr(check, "load_dotenv", lambda path: None)
    monkeypatch.setattr(check.providers, "model_problem", lambda *args: "")


def test_a_good_setup_is_ready_and_sends_nothing(ready, capsys):
    assert check.main([]) == 0
    text = capsys.readouterr().out
    assert "Ready." in text and "PROBLEM" not in text and FakeSMTP.sent == []
    assert "hunter2" not in text and KEY not in text


def test_the_test_email_goes_to_the_operator(ready, capsys):
    assert check.main(["--send-test"]) == 0
    assert [message["To"] for message in FakeSMTP.sent] == [OWNER]


@pytest.mark.parametrize("name,value,says", [
    ("SIGNALOPS_PUBLIC", "1", "will not start"), ("SIGNALOPS_SECRET_KEY", "", "SIGNALOPS_SECRET_KEY is not set"),
    ("SIGNALOPS_SECRET_KEY", "nonsense", "not a valid key"), ("SIGNALOPS_ALLOWED_HOSTS", "other.example", "refuse its own address"),
    ("FLY_APP_NAME", "signalops", "SIGNALOPS_TRUST_PROXY"), ("SIGNALOPS_SMTP_PORT", "abc", "will not start"),
    ("SIGNALOPS_DB", "/no/such/folder/x.sqlite3", "missing or read-only"),
])
def test_each_problem_is_named(ready, monkeypatch, capsys, name, value, says):
    monkeypatch.setenv(name, value)
    if name == "SIGNALOPS_PUBLIC":
        monkeypatch.setenv("SIGNALOPS_HASH_SALT", "x")
    assert check.main([]) == 1
    assert says in capsys.readouterr().out


@pytest.mark.parametrize("values,code,says", [
    ({"OPENAI_API_KEY": "k"}, 1, "SIGNALOPS_MONTHLY_BUDGET is not set"),
    ({"TAVILY_API_KEY": "k", "SIGNALOPS_MONTHLY_BUDGET": "0.5"}, 1, "none can start"),
    ({"OPENAI_API_KEY": "k", "SIGNALOPS_MONTHLY_BUDGET": "100"}, 0, "stops near $100.00"),
    ({"OPENAI_API_KEY": "k", "SIGNALOPS_MONTHLY_BUDGET": "100", "OPENAI_MODEL": "new-model"}, 0, "price of new-model is not known"),
    ({"SIGNALOPS_MONTHLY_BUDGET": "lots"}, 1, "will not start"), ({"SIGNALOPS_HUNTER": "1"}, 0, "written consent"),
    ({}, 0, "without accepting any terms"), ({"SIGNALOPS_TERMS_FILE": "/no/such/terms.txt"}, 1, "will not start"),
])
def test_money_and_terms_are_checked(ready, monkeypatch, capsys, values, code, says):
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    assert check.main([]) == code
    assert says in capsys.readouterr().out


def test_a_refused_login_is_a_problem(ready, monkeypatch, capsys):
    def refuse(self, user, password):
        raise smtplib.SMTPAuthenticationError(535, b"hunter2-secret is wrong")

    monkeypatch.setattr(FakeSMTP, "login", refuse)
    assert check.main([]) == 1
    text = capsys.readouterr().out
    assert "did not accept" in text and "hunter2" not in text


def test_what_demo_visitors_left_is_deleted_and_nothing_else(service):
    from signalops.main import app, upkeep

    ana = register(ANA)
    profile(ana)
    kept = campaign(ana).json()["id"]
    store = app.state.workflow.store
    with store.connect(write=True) as connection:
        for item, workspace, at in (("old", "v-gone", "2026-01-01T00:00:00+00:00"), ("new", "v-gone", "2999-01-01T00:00:00+00:00"), ("mine", "default", "2026-01-01T00:00:00+00:00")):
            connection.execute("INSERT INTO campaigns(id, created_at, mode, payload, workspace_id) SELECT ?, ?, mode, payload, ? FROM campaigns WHERE id=?", (item, at, workspace, kept))
        connection.execute("INSERT INTO usage(day, visitor, count) VALUES ('2026-01-01', 'scrambled', 1)")
        connection.execute("INSERT INTO registrations VALUES ('late', '{}', '2026-01-01T00:00:00+00:00'), ('waiting', '{}', '2999-01-01T00:00:00+00:00')")
    upkeep(app.state.accounts)
    with store.connect() as connection:
        assert [row[0] for row in connection.execute("SELECT digest FROM registrations")] == ["waiting"]  # Names and addresses go when the link does.
        assert {row[0] for row in connection.execute("SELECT id FROM campaigns")} == {kept, "new", "mine"}
        assert connection.execute("SELECT COUNT(*) FROM usage WHERE visitor='scrambled'").fetchone()[0] == 0


def test_a_dead_key_is_found_before_customers_do(ready, monkeypatch, capsys):
    for name, value in {"OPENAI_API_KEY": "sk-secret", "SIGNALOPS_MONTHLY_BUDGET": "100"}.items():
        monkeypatch.setenv(name, value)
    assert check.main([]) == 0
    assert "accepts OPENAI_API_KEY" in capsys.readouterr().out
    monkeypatch.setattr(check.providers, "model_problem", lambda base, key, model: "Model provider refused this server's key.")
    assert check.main([]) == 1
    text = capsys.readouterr().out
    assert "refused this server's key" in text and "sk-secret" not in text
