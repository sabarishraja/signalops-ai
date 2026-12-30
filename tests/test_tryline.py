"""The front page's "write your own line" uses the real checker and touches nothing else."""

import pytest

from signalops import tryline


@pytest.mark.parametrize("line,kind,source", [
    ("Your AI agents triage support conversations.", "evidence", "page"), ("Congrats on closing your Series C!", "unsupported", None),
    ("New AI workloads may create routing gaps.", "seller", "profile"), ("How do you track model usage today?", "ask", None),
    ("Your AI product launch doubled revenue.", "unsupported", None), ("<script>alert(1)</script>", "unsupported", None),
    ("Your AI agents triage support conversations. You also hired forty engineers.", "unsupported", None), ("!!!", "ask", None),
])
def test_a_line_is_judged_like_a_draft(client, line, kind, source):
    assert client.post("/api/try-line", json={"line": line}).json() == {"kind": kind, "source": source}


def test_it_checks_the_words_on_the_page(client):
    page = client.get("/").text
    assert tryline.PAGE in page and tryline.CLAIM in page


@pytest.mark.parametrize("body", [{"line": ""}, {"line": "a" * 161}, {"line": 7}, {}])
def test_it_refuses_what_is_not_a_line(client, body):
    assert client.post("/api/try-line", json=body).status_code == 422


def test_it_is_open_without_signing_in_and_writes_nothing(team, tmp_path):
    store = team.app.state.workflow.store
    with store.connect() as connection:
        before = list(connection.iterdump())
    assert team.post("/api/try-line", json={"line": "Congrats on closing your Series C!"}).status_code == 200
    with store.connect() as connection:
        assert list(connection.iterdump()) == before
