"""What research costs: the estimate, the ledger, the monthly limit in dollars, and who sees it."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from signalops import alerts, costs, crew, monitor, providers, scouts
from signalops.models import now
from signalops.providers import OpenAIClassifier, ProviderError
from signalops.workflow import ServiceFull
from tests.people import ORIGIN, OWNER, person, register, service_env, sign_in
from tests.test_guard import change, companies, flow, made, ready, run, today, used  # noqa: F401

MODEL = OpenAIClassifier("https://model.example/v1", "key", "gpt-4o-mini")


@pytest.fixture(autouse=True)
def no_prices(monkeypatch):
    for name in ("SIGNALOPS_PRICE_INPUT", "SIGNALOPS_PRICE_OUTPUT", "SIGNALOPS_PRICE_SEARCH", "SIGNALOPS_MONTHLY_BUDGET"):
        monkeypatch.setenv(name, "")


def answers(monkeypatch, body):
    monkeypatch.setattr(providers, "_post_once_more", lambda *args: body)
    providers.start_meter()


def spend(store, micros, owner="acme", day=None):
    with store.connect(write=True) as connection:
        store.add_spending(connection, day or now()[:10], owner, costs.Spent(micros=micros, model_calls=1, searches=2))


# ---- The estimate --------------------------------------------------------------------------------

@pytest.mark.parametrize("model, dollars", [
    ("gpt-4o-mini", 0.15 + 0.60), ("gpt-4o-mini-2024-07-18", 0.15 + 0.60), ("gpt-4o", 10 + 40), ("something-new", 10 + 40),
])
def test_a_model_call_costs_its_tokens(model, dollars):
    assert costs.model_micros(model, 1_000_000, 1_000_000) == pytest.approx(dollars * 1_000_000)


def test_the_operators_prices_win(monkeypatch):
    monkeypatch.setenv("SIGNALOPS_PRICE_INPUT", "2")
    monkeypatch.setenv("SIGNALOPS_PRICE_OUTPUT", "8")
    monkeypatch.setenv("SIGNALOPS_PRICE_SEARCH", "0.01")
    assert costs.model_micros("gpt-4o-mini", 500_000, 250_000) == 3_000_000
    assert costs.search_micros() == 10_000


@pytest.mark.parametrize("name", ["SIGNALOPS_PRICE_INPUT", "SIGNALOPS_MONTHLY_BUDGET"])
@pytest.mark.parametrize("value", ["ten", "-1", "nan", "inf"])
def test_a_wrong_number_is_named(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        costs.check_settings()


def test_a_call_is_counted_with_what_it_cost(monkeypatch):
    answers(monkeypatch, {"usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}})
    providers._provider_post("https://x.example", "k", {"model": "gpt-4o-mini"}, "Model provider")
    monkeypatch.setattr(providers, "_post_once_more", lambda *args: {"results": []})
    providers._provider_post("https://x.example", "k", {}, "Search provider")
    assert providers.read_spent() == costs.Spent(micros=150 + 300 + 8000, model_calls=1, searches=1)
    assert providers.read_meter() == {"model_calls": 1, "tokens": 1500, "searches": 1}  # What customers see: no prices.


def test_an_answer_without_a_count_is_charged_for_the_longest_one(monkeypatch):
    answers(monkeypatch, {})
    payload = {"model": "gpt-4o-mini", "max_tokens": 2000, "messages": [{"content": "x" * 4000}]}
    providers._provider_post("https://x.example", "k", payload, "Model provider")
    assert providers.read_spent().micros >= costs.model_micros("gpt-4o-mini", 1000, 2000)


def test_a_refused_call_costs_nothing(monkeypatch):
    def refuse(*args):
        raise ProviderError("no")

    monkeypatch.setattr(providers, "_post_once_more", refuse)
    providers.start_meter()
    with pytest.raises(ProviderError):
        providers._provider_post("https://x.example", "k", {"model": "gpt-4o-mini"}, "Model provider")
    assert providers.read_spent().micros == 0


def test_every_model_call_has_a_longest_answer(monkeypatch):
    sent = []

    def post(url, key, payload, service, timeout=0):
        sent.append(payload)
        raise ProviderError("stop")

    monkeypatch.setattr(providers, "_provider_post", post)
    from signalops.models import Campaign, Evidence
    from tests.test_scouts import scout

    campaign = Campaign(id="c", created_at=now(), name="A")
    page = Evidence(id="e", title="t", url="https://a.example/", excerpt="Acme launched its new pricing today.", retrieved_at=now(), source_type="company page", origin="Fetched public page")
    for call in (lambda: MODEL.classify([page], {"ai": "meaning"}), lambda: MODEL.draft_profile([page], {}), lambda: MODEL.extract_companies([], campaign),
                 lambda: crew._ask(MODEL, "s", {}), lambda: scouts.by_model(scout(), [page], MODEL)):
        with pytest.raises(ProviderError):
            call()
    assert len(sent) == 5 and all(0 < item["max_tokens"] <= 4000 for item in sent)


# ---- The ledger ----------------------------------------------------------------------------------

def test_a_stage_adds_what_it_spent_even_when_it_fails(service, flow, monkeypatch):  # noqa: F811
    ana, operator = ready(), sign_in(OWNER)
    company = companies(operator)["Acme"]["id"]

    def discover(campaign):
        providers._add_spent(costs.Spent(micros=250_000, model_calls=1, searches=3))
        raise ProviderError("The search failed after it was paid for.")

    monkeypatch.setattr(flow.live, "discover", discover)
    started = run(ana, made(ana)).json()["id"]
    assert flow.store.run(started).status == "failed"
    with flow.store.connect() as connection:
        assert [tuple(row) for row in connection.execute("SELECT owner, micros, model_calls, searches FROM spending")] == [(company, 250_000, 1, 3)]
    assert companies(operator)["Acme"]["month_cost"] == 0.25
    assert "month_cost" not in json.dumps(ana.get("/api/workspaces").json())


def test_building_a_profile_is_counted(service, flow, monkeypatch):  # noqa: F811
    from signalops import profiles

    def generate(website, model):
        providers._add_spent(costs.Spent(micros=4000, model_calls=1, searches=0))
        raise profiles.ModelUnavailable("down")

    ana = ready()
    flow.model = object()
    monkeypatch.setattr(profiles, "generate_profile", generate)
    assert ana.post("/api/sellers/generate", json={"website": "https://acme.example"}).status_code == 502
    with flow.store.connect() as connection:
        assert flow.store.spent(connection, now()[:7]) == 4000


def test_a_closed_company_does_not_lower_the_total(service, flow):  # noqa: F811
    ana, operator = ready(), sign_in(OWNER)
    spend(flow.store, 3_000_000, companies(operator)["Acme"]["id"])
    assert ana.request("DELETE", "/api/me", json={"email": "ana@acme.example"}).status_code == 204
    assert operator.get("/api/operator/service").json()["month_cost"] == 3.0


# ---- The limit -----------------------------------------------------------------------------------

def test_a_run_starts_only_when_its_worst_case_fits(service, flow, monkeypatch):  # noqa: F811
    ana, operator = ready(), sign_in(OWNER)
    monkeypatch.setattr(flow, "execute", lambda run_id: None)  # They wait.
    flow.budget = 3_000_000
    spend(flow.store, 1_000_000)
    assert run(ana, made(ana)).status_code == 202  # $1 spent and $1 for this one: within $3.
    assert run(ana, made(ana, "Second")).status_code == 202  # And $1 for the first, which waits.
    refused = run(ana, made(ana, "Third"))
    message = refused.json()["detail"]
    assert refused.status_code == 429 and "this month" in message and "did not use" in message and "$" not in message
    assert (used(operator), today(flow)) == (2, 2)  # The refused one was given back.


def test_last_month_does_not_count(service, flow):  # noqa: F811
    ana = ready()
    flow.budget = 2_000_000
    spend(flow.store, 90_000_000, day="2020-01-31")
    assert run(ana, made(ana)).status_code == 202


def test_a_scheduled_check_waits_instead_of_failing(service, flow):  # noqa: F811
    from datetime import UTC, datetime, timedelta

    ana = ready()
    item = made(ana)
    ana.put(f"/api/campaigns/{item}/watch", json={"interval_hours": 168})
    flow.budget = 0
    assert monitor.tick(flow, datetime.now(UTC) + timedelta(days=8)) == []
    assert issubclass(type(_refusal(flow, item)), ServiceFull)


def _refusal(flow, campaign_id):  # noqa: F811
    try:
        flow.enqueue(campaign_id)
    except ServiceFull as exc:
        return exc
    raise AssertionError("It started.")


def test_the_setting_reaches_the_server_and_the_operator(monkeypatch, tmp_path):
    from signalops.main import app

    service_env(monkeypatch, tmp_path, SIGNALOPS_MONTHLY_BUDGET="100")
    with TestClient(app, base_url=ORIGIN):
        assert app.state.workflow.budget == 100_000_000
        register("ana@acme.example")
        shown = sign_in(OWNER).get("/api/operator/service").json()
        assert (shown["month_cost"], shown["month_budget"], shown["daily_limit"]) == (0, 100, 20)
        assert person().get("/api/operator/service").status_code == 401


def test_the_operator_hears_at_80_percent(service, flow):  # noqa: F811
    store = flow.store
    spend(store, 7_900_000)
    assert alerts._budget(store, 10_000_000, False, alerts.moment())[0] is False
    spend(store, 100_000)
    wrong, words = alerts._budget(store, 10_000_000, False, alerts.moment())
    assert wrong is True and "$8.00 of $10.00" in words
    assert alerts._budget(store, None, False, alerts.moment())[0] == alerts.OFF


def test_the_release_before_can_still_use_the_database(service, flow):  # noqa: F811
    with sqlite3.connect(flow.store.path) as connection:
        assert connection.execute("SELECT value FROM service_state WHERE key='schema.oldest_reader'").fetchone()[0] in ("0", "1")
