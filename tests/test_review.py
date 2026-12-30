"""Review queue, sequencer export and client report."""

import csv
import io
import json
import re

from tests.test_api import accounts, campaign_run, checked, detail


def approve(client, account_id, *channels):
    for draft in detail(client, account_id)["drafts"]:
        if draft["channel"] in channels:
            checked(client.post(f"/api/drafts/{draft['id']}/approve"))


def approvable(client, campaign_id):
    """The best account whose email, follow-up and LinkedIn drafts all pass their checks."""
    for row in accounts(client, campaign_id):
        drafts = {item["channel"]: item for item in detail(client, row["id"])["drafts"]}
        if all(drafts[key]["review"]["status"] == "pass" for key in ("email", "follow_up", "linkedin")):
            return detail(client, row["id"])
    raise AssertionError("No approvable account in the demo data")


def test_queue_lists_pending_drafts_best_account_first(client):
    campaign = campaign_run(client)
    queue = [item for item in checked(client.get("/api/review")) if item["campaign_id"] == campaign]
    assert [item["score"] for item in queue] == sorted((item["score"] for item in queue), reverse=True)
    assert all(draft["status"] == "pending" for item in queue for draft in item["drafts"])
    known = {source["id"] for item in queue for source in item["evidence"]}
    assert all(set(draft["evidence_ids"]) <= known for item in queue for draft in item["drafts"])
    assert all(ground["evidence_id"] in known for item in queue for signal in item["signals"] for ground in signal["grounds"])


def test_approved_drafts_leave_the_queue(client):
    account = approvable(client, campaign_run(client))
    approve(client, account["id"], "email")
    item = next(item for item in checked(client.get("/api/review")) if item["id"] == account["id"])
    assert "email" not in {draft["channel"] for draft in item["drafts"]}
    approve(client, account["id"], *(draft["channel"] for draft in item["drafts"] if draft["review"]["status"] == "pass"))
    left = [item for item in checked(client.get("/api/review")) if item["id"] == account["id"]]
    assert all(draft["review"]["status"] != "pass" for item in left for draft in item["drafts"])


def test_queue_and_report_stay_in_their_workspace(client):
    campaign = campaign_run(client)
    other = checked(client.post("/api/workspaces", json={"name": "Acme"}))["id"]
    headers = {"X-SignalOps-Workspace": other}
    assert checked(client.get("/api/review", headers=headers)) == []
    assert client.get(f"/api/campaigns/{campaign}/report", headers=headers).status_code == 404
    assert client.get("/api/campaigns/missing/report").status_code == 404


def test_public_visitors_cannot_read_each_others_queue_or_report(make_client):
    http, _ = make_client(public_mode=True)
    with http as client:
        mine, theirs = {"X-Forwarded-For": "203.0.113.5"}, {"X-Forwarded-For": "203.0.113.9"}
        campaign = checked(client.post("/api/campaigns", json={"name": "Private", "mode": "demo"}, headers=mine))["id"]
        checked(client.post(f"/api/campaigns/{campaign}/run", headers=mine))
        assert campaign in {item["campaign_id"] for item in checked(client.get("/api/review", headers=mine))}
        assert campaign not in {item["campaign_id"] for item in checked(client.get("/api/review", headers=theirs))}
        assert client.get(f"/api/campaigns/{campaign}/report", headers=mine).status_code == 200
        assert client.get(f"/api/campaigns/{campaign}/report", headers=theirs).status_code == 404


def test_sequencer_export_has_one_row_per_account(client):
    campaign = campaign_run(client)
    account = approvable(client, campaign)
    url = f"/api/export?format=sequencer&campaign_id={campaign}"
    assert list(csv.DictReader(io.StringIO(client.get(url).text))) == []
    approve(client, account["id"], "email", "linkedin")
    response = client.get(url)
    assert response.headers["content-type"].startswith("text/csv")
    assert "sequencer.csv" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 1
    row = rows[0]
    email = next(item["body"] for item in account["drafts"] if item["channel"] == "email")
    assert row["company_name"] == account["name"] and row["website"] == account["domain"]
    assert "Subject: " + row["email_subject"] == email.splitlines()[0]
    assert not row["email_body"].startswith("Subject:") and row["email_body"] in email
    assert row["linkedin_message"] and row["follow_up_body"] == ""  # Not approved, so not exported.
    assert row["email"] == row["first_name"] == row["last_name"] == ""  # Never guessed.
    assert row["source_urls"]


def test_sequencer_export_never_carries_pending_drafts(client):
    campaign = campaign_run(client)
    url = f"/api/export?format=sequencer&approved_only=false&campaign_id={campaign}"
    assert client.get(url).is_success
    assert list(csv.DictReader(io.StringIO(client.get(url).text))) == []


def test_report_cites_sources_and_holds_back_pending_drafts(client):
    campaign = campaign_run(client)
    account = approvable(client, campaign)
    pending = client.get(f"/api/campaigns/{campaign}/report").text
    assert account["name"] in pending and "Simulated" in pending
    assert 'class="approved-draft"' not in pending
    approve(client, account["id"], "email")
    response = client.get(f"/api/campaigns/{campaign}/report")
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    page = response.text
    assert page.count('class="approved-draft"') == 1
    cited = {item for signal in account["signals"] for item in signal["evidence_ids"]}
    titles = [item["title"] for item in account["evidence"] if item["id"] in cited]
    assert titles and all(title.replace("'", "&#x27;").replace("&", "&amp;") in page or title in page for title in titles)
    assert not re.search(r'href="https?://', page)  # Simulated sources are never links.
    assert "<style" not in page and "onclick" not in page


def test_report_escapes_page_text_and_links_only_web_addresses(client):
    campaign = campaign_run(client, name="<script>alert(1)</script>")
    store = client.app.state.workflow.store
    account = store.account(accounts(client, campaign)[0]["id"])
    cited = set(account.signals[0].evidence_ids)
    for index, item in enumerate(source for source in account.evidence if source.id in cited):
        item.excerpt = "<img src=x onerror=alert(1)>"
        item.simulated = False
        item.url = "javascript:alert(1)" if index else "https://example.com/a?b=1&c=2"
    account.mode = "live"
    with store.connect(write=True) as connection:
        store.write_account(connection, account)
    page = client.get(f"/api/campaigns/{campaign}/report").text
    assert "<script>alert" not in page and "<img" not in page and 'href="javascript' not in page
    assert 'href="https://example.com/a?b=1&amp;c=2"' in page


def test_queue_payload_is_plain_json(client):
    campaign_run(client)
    assert "signal_history" not in json.dumps(checked(client.get("/api/review")))


def test_a_line_without_a_source_needs_explicit_acceptance(client):
    account = approvable(client, campaign_run(client))
    draft = next(item for item in account["drafts"] if item["channel"] == "email")
    url = f"/api/drafts/{draft['id']}"
    edited = checked(client.patch(url, json={"body": draft["body"] + "\n\nCongrats on closing your Series C!"}))
    assert edited["review"]["status"] == "pass"  # The checker can be wrong, so this stays a warning, not a block.
    refused = client.post(url + "/approve")
    assert refused.status_code == 409 and "Congrats on closing your Series C!" in refused.json()["detail"]
    assert detail(client, account["id"])["drafts"][0]["status"] == "pending"
    assert checked(client.post(url + "/approve?accept_unsourced=true"))["status"] == "approved"
    page = client.get(f"/api/campaigns/{account['campaign_id']}/report").text
    assert '<mark class="mark-no">Congrats on closing your Series C!</mark>' in page
    assert ">No source</span>" in page and "Confirmed by the person who approved it" in page


def test_accepting_unsourced_lines_does_not_skip_other_checks(client):
    account = approvable(client, campaign_run(client))
    draft = next(item for item in account["drafts"] if item["channel"] == "email")
    url = f"/api/drafts/{draft['id']}"
    checked(client.patch(url, json={"body": draft["body"].split("\n", 1)[1]}))  # No subject: a critical issue.
    assert client.post(url + "/approve?accept_unsourced=true").status_code == 409


def test_undo_puts_an_approved_draft_back(client):
    account = approvable(client, campaign_run(client))
    draft = next(item for item in account["drafts"] if item["channel"] == "email")
    url = f"/api/drafts/{draft['id']}"
    checked(client.post(url + "/approve"))
    undone = checked(client.post(url + "/unapprove"))
    assert undone["status"] == "pending" and undone["approved_at"] is None
    assert (undone["version"], undone["body"]) == (draft["version"], draft["body"])
    assert checked(client.post(url + "/unapprove"))["status"] == "pending"  # Harmless twice.
    waiting = {item["id"] for row in checked(client.get("/api/review")) for item in row["drafts"]}
    assert draft["id"] in waiting


def test_undo_stays_in_its_workspace(client):
    account = approvable(client, campaign_run(client))
    url = f"/api/drafts/{account['drafts'][0]['id']}"
    checked(client.post(url + "/approve"))
    other = checked(client.post("/api/workspaces", json={"name": "Undo elsewhere"}))["id"]
    assert client.post(url + "/unapprove", headers={"X-SignalOps-Workspace": other}).status_code == 404
    assert detail(client, account["id"])["drafts"][0]["status"] == "approved"


def test_an_approval_records_the_lines_a_person_confirmed(client):
    account = approvable(client, campaign_run(client))
    draft = next(item for item in account["drafts"] if item["channel"] == "email")
    url = f"/api/drafts/{draft['id']}"
    line = "Congrats on closing your Series C!"
    checked(client.patch(url, json={"body": draft["body"] + "\n\n" + line}))
    assert checked(client.post(url + "/approve?accept_unsourced=true"))["confirmed_lines"] == [line]
    assert checked(client.patch(url, json={"body": draft["body"]}))["confirmed_lines"] == []
    assert checked(client.post(url + "/approve"))["confirmed_lines"] == []
