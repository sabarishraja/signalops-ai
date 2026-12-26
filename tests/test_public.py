import sqlite3

import pytest
from fastapi.testclient import TestClient

from signalops import public
from signalops.providers import LiveResearch

LIVE = {"name": "Live", "mode": "live", "urls": ["https://acme.example/"]}


def env(monkeypatch, tmp_path, **extra):
    values = {
        "SIGNALOPS_DB": str(tmp_path / "public.sqlite3"), "TAVILY_API_KEY": "", "OPENAI_API_KEY": "", "OPENAI_MODEL": "",
        "SIGNALOPS_PUBLIC": "1", "SIGNALOPS_HASH_SALT": "test-salt",
        "SIGNALOPS_VISITOR_DAILY_RUNS": "2", "SIGNALOPS_SITE_DAILY_RUNS": "3", "SIGNALOPS_TRUST_PROXY": "1",
        **extra,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def public_client(tmp_path, monkeypatch):
    env(monkeypatch, tmp_path)
    monkeypatch.setattr(LiveResearch, "research", lambda self, account: ([], ["No network in tests."]))
    from signalops.main import app

    with TestClient(app) as http:
        yield http


def as_visitor(ip):
    return {"X-Forwarded-For": ip}


def live_run(client, ip):
    campaign = client.post("/api/campaigns", json=LIVE, headers=as_visitor(ip))
    assert campaign.status_code == 201, campaign.text
    return client.post(f"/api/campaigns/{campaign.json()['id']}/run", headers=as_visitor(ip))


def left(client, ip):
    return client.get("/api/public", headers=as_visitor(ip)).json()["live_runs_left"]


def test_public_mode_requires_salt(monkeypatch, tmp_path):
    env(monkeypatch, tmp_path)
    monkeypatch.delenv("SIGNALOPS_HASH_SALT")
    with pytest.raises(RuntimeError, match="SIGNALOPS_HASH_SALT"):
        public.PublicConfig.from_env()


def test_visitor_limit_returns_429_and_offline_is_unlimited(public_client):
    assert left(public_client, "1.1.1.1") == 2
    assert live_run(public_client, "1.1.1.1").status_code == 202
    assert live_run(public_client, "1.1.1.1").status_code == 202
    blocked = live_run(public_client, "1.1.1.1")
    assert blocked.status_code == 429
    assert "live runs" in blocked.json()["detail"]
    assert left(public_client, "1.1.1.1") == 0
    demo = public_client.post("/api/campaigns", json={"name": "Offline"}, headers=as_visitor("1.1.1.1")).json()
    for _ in range(3):
        assert public_client.post(f"/api/campaigns/{demo['id']}/run", headers=as_visitor("1.1.1.1")).status_code == 202


def test_site_limit_across_visitors(public_client):
    for ip in ("1.1.1.1", "2.2.2.2", "3.3.3.3"):
        assert live_run(public_client, ip).status_code == 202
    blocked = live_run(public_client, "4.4.4.4")
    assert blocked.status_code == 429
    assert "public demo" in blocked.json()["detail"]


def test_spoofed_forwarded_for_uses_rightmost_entry(public_client):
    assert live_run(public_client, "1.1.1.1, 9.9.9.9").status_code == 202
    assert live_run(public_client, "2.2.2.2, 9.9.9.9").status_code == 202
    assert live_run(public_client, "3.3.3.3, 9.9.9.9").status_code == 429


def test_conflicting_run_is_not_charged(public_client, monkeypatch):
    monkeypatch.setattr("signalops.workflow.Workflow.execute", lambda self, run_id: None)  # The run stays queued.
    campaign = public_client.post("/api/campaigns", json=LIVE, headers=as_visitor("1.1.1.1")).json()
    assert public_client.post(f"/api/campaigns/{campaign['id']}/run", headers=as_visitor("1.1.1.1")).status_code == 202
    assert left(public_client, "1.1.1.1") == 1
    again = public_client.post(f"/api/campaigns/{campaign['id']}/run", headers=as_visitor("1.1.1.1"))
    assert again.status_code == 409
    assert left(public_client, "1.1.1.1") == 1


def test_site_busy_returns_429(public_client, monkeypatch):
    monkeypatch.setattr("signalops.workflow.Workflow.execute", lambda self, run_id: None)
    monkeypatch.setattr(public_client.app.state.workflow, "max_concurrent", 1)
    demo = [public_client.post("/api/campaigns", json={"name": f"D{i}"}).json() for i in range(2)]
    assert public_client.post(f"/api/campaigns/{demo[0]['id']}/run").status_code == 202
    busy = public_client.post(f"/api/campaigns/{demo[1]['id']}/run")
    assert busy.status_code == 429
    assert busy.json()["detail"] == "The demo is busy, try again in a minute."


def test_only_owner_changes_campaign_but_sample_is_shared(public_client):
    mine = as_visitor("1.1.1.1")
    campaign = public_client.post("/api/campaigns", json={"name": "Mine"}, headers=mine).json()
    # Another visitor's campaign is outside the caller's workspace, so it looks absent rather than forbidden.
    assert public_client.post(f"/api/campaigns/{campaign['id']}/run", headers=as_visitor("2.2.2.2")).status_code == 404
    assert public_client.post(f"/api/campaigns/{campaign['id']}/run", headers=mine).status_code == 202
    account = public_client.get("/api/accounts", params={"campaign_id": campaign["id"]}, headers=mine).json()[0]
    draft = public_client.get(f"/api/accounts/{account['id']}", headers=mine).json()["drafts"][0]
    stranger = public_client.patch(f"/api/drafts/{draft['id']}", json={"body": "x"}, headers=as_visitor("2.2.2.2"))
    assert stranger.status_code == 404
    sample = next(item for item in public_client.get("/api/campaigns").json() if item["is_sample"])
    sample_account = public_client.get("/api/accounts", params={"campaign_id": sample["id"]}).json()[0]
    sample_draft = public_client.get(f"/api/accounts/{sample_account['id']}").json()["drafts"][0]
    url = f"/api/drafts/{sample_draft['id']}"
    other = as_visitor("2.2.2.2")
    refused = [public_client.patch(url, json={"body": sample_draft["body"] + " Thanks."}, headers=other),
               *(public_client.post(f"{url}/{action}", headers=other) for action in ("approve", "unapprove", "regenerate"))]
    assert [item.status_code for item in refused] == [403] * 4 and "own copy" in refused[0].json()["detail"]
    assert public_client.get(f"/api/accounts/{sample_account['id']}").json()["drafts"][0] == sample_draft
    # Their own copy can be approved, and takes the sample's place in their queue only.
    assert public_client.post(f"/api/drafts/{draft['id']}/approve", headers=mine).status_code == 200
    assert {item["campaign_id"] for item in public_client.get("/api/review", headers=mine).json()} == {campaign["id"]}
    assert {item["campaign_id"] for item in public_client.get("/api/review", headers=other).json()} == {sample["id"]}


def test_demo_reset_disabled_in_public_mode(public_client):
    response = public_client.post("/api/demo/reset")
    assert response.status_code == 403


def test_ip_is_stored_hashed(public_client, tmp_path):
    live_run(public_client, "203.0.113.77")
    with sqlite3.connect(tmp_path / "public.sqlite3") as connection:
        rows = [*connection.execute("SELECT * FROM usage"), *connection.execute("SELECT payload FROM campaigns")]
    assert rows
    assert not any("203.0.113.77" in str(row) for row in rows)


def test_local_mode_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "local.sqlite3"))
    monkeypatch.delenv("SIGNALOPS_PUBLIC", raising=False)
    from signalops.main import app

    with TestClient(app) as http:
        assert http.get("/api/public").json() == {"enabled": False, "live_runs_left": None}
        assert http.post("/api/demo/reset").status_code == 200


def test_allowed_hosts_from_env(monkeypatch):
    monkeypatch.setenv("SIGNALOPS_ALLOWED_HOSTS", "signalops.example.com, localhost")
    assert public.allowed_hosts() == ["signalops.example.com", "localhost"]
    monkeypatch.delenv("SIGNALOPS_ALLOWED_HOSTS")
    assert "127.0.0.1" in public.allowed_hosts()


def test_cleanup_removes_old_campaigns_and_reseeds_sample(public_client):
    from datetime import UTC, datetime, timedelta

    from signalops.main import seed_demo

    flow = public_client.app.state.workflow
    old = public_client.post("/api/campaigns", json={"name": "Old"}).json()
    fresh = public_client.post("/api/campaigns", json={"name": "Fresh"}).json()
    public_client.post(f"/api/campaigns/{old['id']}/run")
    with flow.store.connect(write=True) as connection:
        connection.execute("DELETE FROM campaigns WHERE json_extract(payload, '$.is_sample')=1")
        connection.execute("INSERT INTO usage VALUES ('2000-01-01', 'x', 1)")
    later = datetime.now(UTC) + timedelta(hours=25)
    with flow.store.connect(write=True) as connection:  # Make only "Old" older than a day.
        connection.execute("UPDATE campaigns SET created_at=? WHERE id=?", ((later - timedelta(hours=30)).isoformat(), old["id"]))
        connection.execute("UPDATE campaigns SET created_at=? WHERE id=?", ((later - timedelta(hours=1)).isoformat(), fresh["id"]))
    assert public.cleanup(flow, lambda: seed_demo(flow), now=later) == 1
    names = {item["name"] for item in public_client.get("/api/campaigns").json()}
    assert "Old" not in names and "Fresh" in names
    assert any(item["is_sample"] for item in public_client.get("/api/campaigns").json())
    assert public_client.get("/api/accounts", params={"campaign_id": old["id"]}).json() == []
    with flow.store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM usage WHERE day='2000-01-01'").fetchone()[0] == 0


def test_cleanup_skips_active_campaigns(public_client, monkeypatch):
    from datetime import UTC, datetime, timedelta

    monkeypatch.setattr("signalops.workflow.Workflow.execute", lambda self, run_id: None)
    flow = public_client.app.state.workflow
    busy = public_client.post("/api/campaigns", json={"name": "Busy"}).json()
    public_client.post(f"/api/campaigns/{busy['id']}/run")
    assert public.cleanup(flow, lambda: None, now=datetime.now(UTC) + timedelta(days=3)) == 0
    assert "Busy" in {item["name"] for item in public_client.get("/api/campaigns").json()}


def test_allowed_hosts_from_dotenv_apply_to_the_app(tmp_path):
    import subprocess
    import sys

    script = (
        "import os, dotenv\n"
        "def fake(*args, **kwargs):\n"
        "    os.environ['SIGNALOPS_ALLOWED_HOSTS'] = 'dotenv-host.example'\n"
        "    return True\n"
        "dotenv.load_dotenv = fake\n"
        "from signalops.main import app\n"
        "hosts = [m.kwargs.get('allowed_hosts') for m in app.user_middleware if m.kwargs.get('allowed_hosts')]\n"
        "print(hosts)\n"
    )
    env = {key: value for key, value in __import__("os").environ.items() if key != "SIGNALOPS_ALLOWED_HOSTS"}
    output = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, check=True).stdout
    assert "dotenv-host.example" in output


def test_health_check_answers_any_host_but_other_routes_do_not(client):
    assert client.get("/api/health", headers={"Host": "172.19.44.201:8080"}).status_code == 200
    assert client.get("/api/settings", headers={"Host": "172.19.44.201:8080"}).status_code == 400


def test_reservations_are_atomic_under_concurrency(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from signalops.store import Store

    store = Store(tmp_path / "race.sqlite3")
    store.initialize()
    config = public.PublicConfig(enabled=True, visitor_daily=3, site_daily=100, trust_proxy=False, salt="s", max_concurrent=3)

    def attempt(_):
        try:
            with store.connect(write=True) as connection:
                public.reserve(connection, config, "visitor")
            return True
        except public.LimitExceeded:
            return False

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))
    assert results.count(True) == 3
    with store.connect() as connection:
        assert public.remaining(connection, config, "visitor") == 0


def test_refund_never_goes_below_zero(tmp_path):
    from signalops.store import Store

    store = Store(tmp_path / "refund.sqlite3")
    store.initialize()
    config = public.PublicConfig(enabled=True, visitor_daily=3, site_daily=3, trust_proxy=False, salt="s", max_concurrent=1)
    with store.connect(write=True) as connection:
        public.reserve(connection, config, "v")
        public.refund(connection, "v")
        public.refund(connection, "v")
        assert public.remaining(connection, config, "v") == 3


def test_failed_import_is_refunded(public_client):
    campaign = public_client.post("/api/campaigns", json=LIVE, headers=as_visitor("4.4.4.4")).json()
    response = public_client.post(f"/api/campaigns/{campaign['id']}/import", json={"companies": ["x"] * 21},
                                  headers=as_visitor("4.4.4.4"))
    assert response.status_code == 422
    assert left(public_client, "4.4.4.4") == 2


def test_campaign_creation_is_capped_per_visitor(tmp_path, monkeypatch):
    env(monkeypatch, tmp_path, SIGNALOPS_VISITOR_DAILY_CAMPAIGNS="2")
    from signalops.main import app

    with TestClient(app) as http:
        for _ in range(2):
            assert http.post("/api/campaigns", json={"name": "Offline"}, headers=as_visitor("5.5.5.5")).status_code == 201
        blocked = http.post("/api/campaigns", json={"name": "Offline"}, headers=as_visitor("5.5.5.5"))
        assert blocked.status_code == 429
        assert "campaigns" in blocked.json()["detail"]
        assert left(http, "5.5.5.5") == 2  # Campaign creation does not use live runs.
        assert http.post("/api/campaigns", json={"name": "Offline"}, headers=as_visitor("6.6.6.6")).status_code == 201
