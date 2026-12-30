"""The tool that tests Resend and saves its settings. No email is sent and Fly is never called."""

import subprocess

import pytest

from tools import email_setup

KEY = "re_test_key"


@pytest.fixture
def steps(monkeypatch):
    seen = {"sent": [], "fly": [], "answer": "y", "works": True, "code": 0}
    monkeypatch.setattr(email_setup.getpass, "getpass", lambda _: f" {KEY} ")
    monkeypatch.setattr("builtins.input", lambda _: seen["answer"])

    def send(self, to, subject, body, unsubscribe=""):
        seen["sent"].append((self, to))
        return seen["works"]

    def run(command, **options):
        seen["fly"].append((command, options["input"]))
        return subprocess.CompletedProcess(command, seen["code"])

    monkeypatch.setattr(email_setup.Mailer, "send", send)
    monkeypatch.setattr(email_setup.subprocess, "run", run)
    return seen


def test_a_working_key_is_saved_without_being_shown(steps, capsys):
    assert email_setup.main(["me@example.com", "--save", "signalops"]) == 0
    mailer, to = steps["sent"][0]
    assert (mailer.host, mailer.port, mailer.user, mailer.password, to) == ("smtp.resend.com", 587, "resend", KEY, "me@example.com")
    command, saved = steps["fly"][0]
    assert command[1:] == ["secrets", "import", "--stage", "--app", "signalops"]
    assert KEY not in " ".join(command) and KEY not in capsys.readouterr().out
    assert saved.splitlines() == ["SIGNALOPS_SMTP_HOST=smtp.resend.com", "SIGNALOPS_SMTP_PORT=587", "SIGNALOPS_SMTP_USER=resend",
                                  f"SIGNALOPS_SMTP_PASSWORD={KEY}", f"SIGNALOPS_SMTP_FROM={email_setup.SENDER}"]


@pytest.mark.parametrize("change", [{"works": False}, {"answer": "n"}, {"answer": ""}])
def test_nothing_is_saved_unless_the_email_arrived(steps, change):
    steps.update(change)
    assert email_setup.main(["me@example.com", "--save", "signalops"]) == 1
    assert steps["fly"] == []


def test_without_save_it_only_tests(steps):
    assert email_setup.main(["me@example.com"]) == 0
    assert len(steps["sent"]) == 1 and steps["fly"] == []


def test_a_failed_save_is_said(steps, capsys):
    steps["code"] = 1
    assert email_setup.main(["me@example.com", "--save", "signalops"]) == 1
    assert "not saved" in capsys.readouterr().out


def test_gmail_sends_as_the_account_itself(steps, monkeypatch):
    monkeypatch.setattr(email_setup.getpass, "getpass", lambda _: "abcd efgh ijkl mnop")
    assert email_setup.main(["me@example.com", "--gmail", "signalops.pilot@gmail.com", "--save", "signalops"]) == 0
    mailer = steps["sent"][0][0]
    assert (mailer.host, mailer.user, mailer.password, mailer.sender) == (
        "smtp.gmail.com", "signalops.pilot@gmail.com", "abcdefghijklmnop", "SignalOps <signalops.pilot@gmail.com>")
    assert "SIGNALOPS_SMTP_PASSWORD=abcdefghijklmnop" in steps["fly"][0][1].splitlines()


@pytest.mark.parametrize("password", ["", "my own password", "abcdefghijklmno1"])
def test_only_an_app_password_is_taken_for_gmail(steps, monkeypatch, password):
    monkeypatch.setattr(email_setup.getpass, "getpass", lambda _: password)
    assert email_setup.main(["me@example.com", "--gmail", "signalops.pilot@gmail.com"]) == 1
    assert steps["sent"] == []


@pytest.mark.parametrize("key", ["", "sk-wrong", "re_two\nlines"])
def test_a_wrong_key_stops_early(steps, monkeypatch, key):
    monkeypatch.setattr(email_setup.getpass, "getpass", lambda _: key)
    assert email_setup.main(["me@example.com"]) == 1
    assert steps["sent"] == []
