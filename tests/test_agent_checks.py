"""Checking an edited agent against the sentences people marked right or wrong."""

import pytest

from signalops import agents, scouts
from signalops.models import JudgedSentence, Verdict
from tests.people import OWNER, join, sign_in
from tests.test_scouts import PARTNER, demo_scout, run_with, scout


def sentence(text, kind="company", by_phrase=True):
    return JudgedSentence(kind=kind, title="Page", url="https://acme.example/", text=text, by_phrase=by_phrase)


def mark(verdict, *sentences, account="a1", agent="scout-1", signal="s1"):
    return Verdict(account_id=account, signal_id=signal, agent_id=agent, verdict=verdict, evidence_ids=["e1"], at="x", sentences=list(sentences))


ACCOUNTS = {"a1": ("Acme", "acme.example"), "a2": ("Acme", "acme.example"), "b1": ("Birch", "birch.example")}


def check(edited, *marks, saved=None):
    return scouts.check_marks(edited, saved or scout(), marks, ACCOUNTS)


def test_right_marks_must_be_found_and_wrong_ones_left_out():
    result = check(scout(phrases=["strategic partnership"]), mark("right", sentence("Acme partnered with Birch")),
                   mark("wrong", sentence("Acme is a strategic partnership"), account="b1"))
    lost, kept = result.results
    assert (lost.verdict, lost.finds, lost.found_before, lost.reason) == ("right", False, True, "No phrase matches it.")
    assert (kept.verdict, kept.finds, kept.account) == ("wrong", True, "Birch")


def test_one_found_sentence_is_enough():
    [item] = check(scout(), mark("right", sentence("Nothing here"), sentence("Acme partnered with Birch"))).results
    assert item.finds and item.quote == "Acme partnered with Birch"
    [item] = check(scout(), mark("wrong", sentence("Nothing here"), sentence("Acme partnered with Birch"))).results
    assert item.finds


@pytest.mark.parametrize("changes, judged, reason", [
    ({"sources": ["news"]}, sentence("Acme partnered with Birch"), "does not read"),
    ({}, sentence("Acme may have partnered with Birch"), "may"),
    ({}, sentence("Acme works alongside Birch", by_phrase=False), "model"),
])
def test_a_miss_says_why(changes, judged, reason):
    [item] = check(scout(**changes), mark("right", judged)).results
    assert not item.finds and reason in item.reason


def test_the_same_mark_in_two_campaigns_counts_once():
    said = sentence("Acme partnered with Birch")
    assert len(check(scout(), mark("right", said), mark("right", said, account="a2"), mark("right", said, account="b1")).results) == 2


def test_other_agents_marks_and_old_marks_are_not_checked():
    result = check(scout(), mark("right", sentence("Acme partnered with Birch"), agent="signals"), mark("wrong"))
    assert result.results == [] and result.unchecked == 1


def test_the_whole_sentence_around_a_quote_is_kept():
    text = "Hello. Last week Acme partnered with Birch in Oslo. Bye."
    assert agents.fair_sentence("partnered with Birch", text, False) == "Last week Acme partnered with Birch in Oslo"
    assert agents.fair_sentence("partnered with Birch", "We may have partnered with Birch.", False) is None


def test_a_mark_written_by_the_earlier_version_still_reads():
    old = mark("right").model_dump(exclude={"sentences"})
    assert Verdict.model_validate(old).sentences == []


def found_signal(client, made):
    campaign = run_with(client, made["id"])
    for item in client.get("/api/accounts", params={"campaign_id": campaign["id"]}).json():
        account = client.get(f"/api/accounts/{item['id']}").json()
        for signal in account["signals"]:
            if signal["agent_id"] == made["id"]:
                return account, signal
    raise AssertionError("The agent found nothing.")


def body(made, **changes):
    return {key: made[key] for key in ("name", "looks_for", "phrases", "sources", "points", "topic", "why_it_matters", "timing", "search")} | changes


def test_an_edit_is_checked_against_the_marks_and_saves_nothing(client):
    made = demo_scout(client)
    account, signal = found_signal(client, made)
    url = f"/api/scouts/{made['id']}/check"
    assert client.post(url, json=body(made)).json() == {"results": [], "unchecked": 0}

    [said] = client.put(f"/api/accounts/{account['id']}/signals/{signal['id']}/verdict", json={"verdict": "wrong"}).json()
    texts = {item["id"]: item["excerpt"] for item in account["evidence"]}
    assert len(said["sentences"]) == len(signal["grounds"])
    for ground, kept in zip(signal["grounds"], said["sentences"], strict=True):
        assert ground["quote"] in kept["text"] and kept["text"] in texts[ground["evidence_id"]] and kept["by_phrase"]

    [same] = client.post(url, json=body(made)).json()["results"]
    assert same["finds"] and same["found_before"] and same["verdict"] == "wrong" and same["account"] == account["name"]
    [better] = client.post(url, json=body(made, phrases=["zeppelin"])).json()["results"]
    assert not better["finds"] and better["found_before"]
    assert next(item for item in client.get("/api/agents").json() if item["key"] == made["id"])["scout"]["phrases"] == made["phrases"]


def test_built_in_signals_keep_no_sentence(client):
    made = demo_scout(client)
    account, _ = found_signal(client, made)
    built_in = next(item for item in account["signals"] if not item["agent_id"])
    [said] = client.put(f"/api/accounts/{account['id']}/signals/{built_in['id']}/verdict", json={"verdict": "right"}).json()
    assert said["sentences"] == []


def test_an_agent_of_another_workspace_is_not_found(client):
    other = client.post("/api/workspaces", json={"name": "Other"}).json()["id"]
    made = client.post("/api/scouts", json=PARTNER).json()
    assert client.post("/api/scouts/nothing/check", json=PARTNER).status_code == 404
    assert client.post(f"/api/scouts/{made['id']}/check", json=PARTNER, headers={"X-SignalOps-Workspace": other}).status_code == 404


def test_a_viewer_cannot_check(team):
    owner = sign_in(OWNER)
    made = owner.post("/api/scouts", json=PARTNER).json()
    viewer = join(owner, "client@brand.example", "viewer")
    assert viewer.post(f"/api/scouts/{made['id']}/check", json=PARTNER).status_code == 403
