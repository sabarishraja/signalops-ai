import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def no_provider_keys(monkeypatch):
    """No test may reach a paid provider with the developer's real keys from .env. Empty values are not refilled."""
    for key in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY"):
        monkeypatch.setenv(key, "")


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
