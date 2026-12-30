import os

import pytest
from fastapi.testclient import TestClient


def pytest_collection_modifyitems(items):
    """tools/check_all.py runs a long file as several processes. CHECK_SHARD=2/3 is every third test, from the second."""
    shard = os.getenv("CHECK_SHARD")
    if shard:
        part, parts = map(int, shard.split("/"))
        items[:] = items[part - 1::parts]


# Where backups and alerts go.
OUTSIDE = ("BUCKET_NAME", "AWS_ENDPOINT_URL_S3", "AWS_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "SIGNALOPS_BACKUP_KEY", "SIGNALOPS_ALERT_WEBHOOK")

# What the owner may choose in .env, which changes what a server does.
CHOICES = ("SIGNALOPS_MONTHLY_BUDGET", "SIGNALOPS_PRICE_INPUT", "SIGNALOPS_PRICE_OUTPUT", "SIGNALOPS_PRICE_SEARCH", "SIGNALOPS_TERMS_FILE",
           "SIGNALOPS_HUNTER", "SIGNALOPS_SUPPORT_EMAIL")


@pytest.fixture(autouse=True)
def no_provider_keys(monkeypatch):
    """No test may reach a paid provider, a real CRM or the real backups with the values in .env. Empty ones are not refilled."""
    for key in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY", "HUBSPOT_TOKEN", "HUNTER_API_KEY", *OUTSIDE, *CHOICES):
        monkeypatch.setenv(key, "")
    from signalops import providers

    monkeypatch.setattr(providers, "OUTCOMES", {})  # One test's failures are not another's.


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The app with an isolated database and no provider keys."""
    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("TAVILY_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_MODEL", "")
    from signalops.main import app

    with TestClient(app) as http:
        yield http


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    def make(public_mode=False):
        monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "profiles.sqlite3"))
        # Empty, not unset: an unset key would be refilled from the developer's .env file.
        monkeypatch.setenv("OPENAI_API_KEY", "")
        monkeypatch.setenv("OPENAI_MODEL", "")
        monkeypatch.setenv("TAVILY_API_KEY", "")
        if public_mode:
            monkeypatch.setenv("SIGNALOPS_PUBLIC", "1")
            monkeypatch.setenv("SIGNALOPS_HASH_SALT", "salt")
            monkeypatch.setenv("SIGNALOPS_TRUST_PROXY", "1")
        from signalops import profiles
        from tests.test_profiles import fake_fetch

        monkeypatch.setattr(profiles, "fetch_page_and_links", fake_fetch)
        from signalops.main import app

        return TestClient(app), app
    return make


@pytest.fixture
def team(tmp_path, monkeypatch):
    """A private team server: accounts on, by invitation. Yields the running app's own client, signed out."""
    from tests.people import ORIGIN, accounts_env

    accounts_env(monkeypatch, tmp_path)
    from signalops.main import app

    with TestClient(app, base_url=ORIGIN) as http:
        yield http


@pytest.fixture
def service(tmp_path, monkeypatch):
    """The hosted service: companies register. Yields the running app's own client, signed out."""
    from tests.people import ORIGIN, service_env

    service_env(monkeypatch, tmp_path)
    from signalops.main import app

    with TestClient(app, base_url=ORIGIN) as http:
        yield http
