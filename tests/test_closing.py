"""A company leaves: seven days to change its mind, then nothing of it is left. And contract dates, with reminders."""

import sqlite3
from contextlib import closing as shut
from datetime import timedelta

import pytest

from signalops import closing
from signalops.accounts import moment
from tests.people import OWNER, invite, join, mail_to, person, register, sign_in
from tests.test_companies import profile
from tests.test_guard import ANA, BO, flow, ready  # noqa: F401
from tests.test_isolation import acme  # noqa: F401

WEEK = timedelta(days=7, minutes=1)
TERM = {"plan": "Pilot", "starts_on": "2027-01-01", "ends_on": "2027-03-31", "invoice_reference": "INV-7"}


def space(client):
    return client.get("/api/workspaces").json()[0]["id"]


def close(client, name="Acme", workspace=None):
    return client.post(f"/api/workspaces/{workspace or space(client)}/company/close", json={"company": name})


def company_id(operator, name="Acme"):
    return next(item["id"] for item in operator.get("/api/operator/companies").json() if item["name"] == name)


def tick(time=None):
    from signalops.main import app

    closing.tick(app.state.accounts, time)


def after_a_week():
    tick(moment() + WEEK)


def in_database(path, words):
    """Every table that still holds one of these words."""
    with shut(sqlite3.connect(path)) as connection:
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {(table, word) for table in tables for row in connection.execute(f"SELECT * FROM {table}")
                for word in words if any(word in str(value) for value in row)}


def test_closing_waits_a_week_and_everyone_is_told(service):
    ana = register(ANA)
    bo = join(ana, BO, "viewer", space(ana))
    found = close(ana)
    assert found.status_code == 200 and found.json()["closes_at"][:10] == (moment() + timedelta(days=7)).date().isoformat()
    tick()
    assert bo.get("/api/workspaces").json()[0]["company"]["closes_at"] == found.json()["closes_at"]
    for email in (ANA, OWNER):
        message = mail_to(email)[-1]
        assert "will be deleted" in message["Subject"] and "Ana Silva" in message.get_content()
    assert not [item for item in mail_to(BO) if "deleted" in item["Subject"]]
    assert close(ana).status_code == 409  # Asking again must not move the date.
    assert "workspace.closing_scheduled" in [item["action"] for item in ana.get("/api/audit").json()]


@pytest.mark.parametrize("name", ["", "acme inc", "Beta"])
def test_the_name_has_to_match(service, name):
    ana = register(ANA)
    assert close(ana, name).status_code == 422
    assert ana.get("/api/workspaces").json()[0]["company"]["closes_at"] is None


def test_only_an_owner_of_the_first_workspace_can_close(service):
    ana = register(ANA)
    side = ana.post("/api/workspaces", json={"name": "Client"}).json()["id"]
    main = next(item["id"] for item in ana.get("/api/workspaces").json() if item["id"] != side)
    member, client = join(ana, "mia@acme.example", "member", main), join(ana, BO, "owner", side)
    assert close(member, workspace=main).status_code == 403
    assert close(client, workspace=side).status_code == 403
    assert close(ana, workspace=side).status_code == 403
    assert client.get(f"/api/workspaces/{side}/company/download").status_code == 403
    key = ana.post(f"/api/workspaces/{main}/keys", json={"name": "K", "role": "member"}).json()["key"]
    assert person().post(f"/api/workspaces/{main}/company/close", json={"company": "Acme"}, headers={"Authorization": f"Bearer {key}"}).status_code == 403


def test_a_company_can_be_kept(service):
    ana = register(ANA)
    close(ana)
    kept = ana.delete(f"/api/workspaces/{space(ana)}/company/close")
    assert kept.status_code == 200 and kept.json()["closes_at"] is None
    assert "stays" in mail_to(ANA)[-1]["Subject"] and "stays" in mail_to(OWNER)[-1]["Subject"]
    after_a_week()
    assert space(ana)
    assert ana.delete(f"/api/workspaces/{space(ana)}/company/close").status_code == 409


def test_nothing_of_a_closed_company_is_left(acme, tmp_path):  # noqa: F811
    ana, ids = acme
    path = tmp_path / "accounts.sqlite3"
    operator = sign_in(OWNER)
    number = company_id(operator)
    operator.put(f"/api/operator/companies/{number}/contract", json=TERM)
    bo = register(BO, "Beta", "beta.example", name="Bo Berg")
    assert profile(bo, company="Beta", product="Beta Desk", url="https://beta.example/desk").status_code == 201
    before = bo.get(f"/api/workspaces/{space(bo)}/download").json()["campaigns"]
    words = [ANA, "Ana Silva", "Acme", "acme.example", "Secret remark", *(value for key, value in ids.items() if key not in ("signal_id", "evidence_id"))]
    assert ("outcomes", ids["draft_id"]) in in_database(path, words)
    close(ana)
    after_a_week()
    assert in_database(path, words) == set()
    assert all(table == "spending" for table, _ in in_database(path, [number]))  # What the month cost, without a name.
    raw = b"".join(item.read_bytes() for item in tmp_path.glob("accounts.sqlite3*"))
    assert not [word for word in words[:5] if word.encode() in raw]  # Not in the file's free space either.
    assert ana.get("/api/workspaces").status_code == 401
    assert "was deleted" in mail_to(ANA)[-1]["Subject"] and "was deleted" in mail_to(OWNER)[-1]["Subject"]
    assert bo.get(f"/api/workspaces/{space(bo)}/download").json()["campaigns"] == before
    assert operator.get("/api/session").json()["operator"]


def test_people_in_another_company_keep_their_account(service):
    ana, bo = register(ANA), register(BO, company="Beta", website="beta.example")
    invite(ana, BO, "owner", space(ana))
    waiting = bo.get("/api/session").json()["invitations"][0]["id"]
    assert bo.post(f"/api/invitations/{waiting}/accept").status_code == 200
    close(ana)
    after_a_week()
    assert [item["name"] for item in bo.get("/api/workspaces").json()] == ["Beta"]


def test_closing_gives_no_fresh_allowance(service):
    ana, operator = register(ANA), sign_in(OWNER)
    operator.patch(f"/api/operator/companies/{company_id(operator)}", json={"run_limit": 3})
    close(ana)
    after_a_week()
    found = register(ANA).get("/api/workspaces").json()[0]["company"]
    assert found["run_limit"] - found["runs_used"] == 3


def test_a_running_stage_delays_the_deletion(service, flow):  # noqa: F811
    from signalops.models import CampaignInput

    ana = ready()
    here = space(ana)
    campaign = flow.store.create_campaign(CampaignInput(name="Slow", mode="demo"), workspace_id=here)
    run = flow.enqueue(campaign.id)
    with flow.store.connect(write=True) as connection:
        run.status = "running"
        flow.store.write_run(connection, run)
    close(ana)
    after_a_week()
    assert ana.get("/api/workspaces").status_code == 200  # Still there, and the run was told to stop.
    stopped = flow.store.run(run.id)
    assert stopped.cancellation_requested
    with flow.store.connect(write=True) as connection:
        stopped.status = "cancelled"
        flow.store.write_run(connection, stopped)
    after_a_week()
    assert ana.get("/api/workspaces").status_code == 401


def test_the_company_download_has_every_workspace(service):
    ana = register(ANA)
    ana.post("/api/workspaces", json={"name": "Client"})
    main = next(item["id"] for item in ana.get("/api/workspaces").json() if item["name"] == "Acme")
    answer = ana.get(f"/api/workspaces/{main}/company/download")
    assert answer.status_code == 200 and "signalops-acme-company-data.json" in answer.headers["content-disposition"]
    body = answer.json()
    assert body["company"]["name"] == "Acme" and {item["workspace"]["name"] for item in body["workspaces"]} == {"Acme", "Client"}
    assert all("campaigns" in item and "audit" in item for item in body["workspaces"])


def test_the_operator_can_close_and_only_the_operator_can_undo_that(service):
    ana, operator = register(ANA), sign_in(OWNER)
    route = f"/api/operator/companies/{company_id(operator)}"
    operator.patch(route, json={"status": "suspended"})
    assert operator.post(f"{route}/close").json()["closes_at"]
    assert operator.post(f"{route}/close").status_code == 409
    operator.patch(route, json={"status": "active"})
    assert ana.delete(f"/api/workspaces/{space(ana)}/company/close").status_code == 403
    assert operator.delete(f"{route}/close").json()["closes_at"] is None
    assert operator.delete(f"{route}/close").status_code == 409
    assert operator.post("/api/operator/companies/none/close").status_code == 404


def test_a_suspended_company_that_closes_starts_suspended_again(service):
    register(ANA)
    operator = sign_in(OWNER)
    route = f"/api/operator/companies/{company_id(operator)}"
    operator.patch(route, json={"status": "suspended"})
    operator.post(f"{route}/close")
    after_a_week()
    register(ANA)
    assert operator.get("/api/operator/companies").json()[0]["status"] == "suspended"


# ---- Contracts -----------------------------------------------------------------------------------

def reminders():
    return [item["Subject"] for item in mail_to(OWNER) if "plan" in item["Subject"]]


def test_the_operator_records_a_contract_and_owners_see_it(service):
    ana, operator = register(ANA), sign_in(OWNER)
    viewer = join(ana, BO, "viewer", space(ana))
    route = f"/api/operator/companies/{company_id(operator)}"
    assert operator.put(f"{route}/contract", json=TERM).json()["contract"] == TERM
    listed = operator.get("/api/operator/companies").json()[0]
    assert (listed["plan"], listed["ends_on"]) == ("Pilot", "2027-03-31")
    assert ana.get(f"/api/workspaces/{space(ana)}/company").json()["contract"] == TERM
    assert viewer.get(f"/api/workspaces/{space(ana)}/company").json()["contract"] is None
    assert ana.put(f"{route}/contract", json=TERM).status_code == 403
    assert "Pilot" in next(item["summary"] for item in ana.get("/api/audit").json() if item["action"] == "company.contract_changed")


@pytest.mark.parametrize("change", [{"plan": " "}, {"ends_on": "2026-12-01"}, {"ends_on": "soon"}, {"starts_on": None}, {"price": 5}])
def test_a_contract_that_makes_no_sense_is_refused(service, change):
    register(ANA)
    operator = sign_in(OWNER)
    assert operator.put(f"/api/operator/companies/{company_id(operator)}/contract", json=TERM | change).status_code == 422


def test_reminders_come_once_each_and_nothing_stops(service):
    ana, operator = register(ANA), sign_in(OWNER)
    today = moment()
    last = (today + timedelta(days=100)).date()
    operator.put(f"/api/operator/companies/{company_id(operator)}/contract", json=TERM | {"starts_on": "2026-01-01", "ends_on": last.isoformat()})
    for passed, sent in ((0, 0), (39, 0), (40, 1), (41, 1), (70, 2), (93, 3), (99, 3), (100, 4), (120, 4)):
        tick(today + timedelta(days=passed))
        assert len(reminders()) == sent, passed
    assert "in 60 days" in reminders()[0] and "today" in reminders()[3]
    assert ana.get("/api/workspaces").status_code == 200


def test_dates_already_close_do_not_send_the_missed_reminders(service):
    register(ANA)
    operator = sign_in(OWNER)
    last = (moment() + timedelta(days=20)).date().isoformat()
    route = f"/api/operator/companies/{company_id(operator)}/contract"
    operator.put(route, json=TERM | {"starts_on": "2026-01-01", "ends_on": last})
    tick()
    assert reminders() == []
    tick(moment() + timedelta(days=14))
    assert len(reminders()) == 1
    operator.put(route, json=TERM | {"starts_on": "2026-01-01", "ends_on": last, "invoice_reference": "INV-8"})
    tick(moment() + timedelta(days=14))
    assert len(reminders()) == 1  # The same end date does not start over.


def test_a_company_that_is_closing_gets_no_renewal_reminder(service):
    ana, operator = register(ANA), sign_in(OWNER)
    operator.put(f"/api/operator/companies/{company_id(operator)}/contract",
                 json=TERM | {"starts_on": "2026-01-01", "ends_on": (moment() + timedelta(days=8)).date().isoformat()})
    close(ana)
    tick(moment() + timedelta(days=2))
    assert reminders() == []
