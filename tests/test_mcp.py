"""The read-only MCP server, driven over its JSON-RPC interface against the real app."""

import io
import json

import pytest

from signalops.mcp_server import TOOLS, Server, SignalOps, serve
from tests.test_api import campaign_run


@pytest.fixture
def server(client):
    return Server(SignalOps(client)), client


def call(server, tool, **arguments):
    reply = server.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})
    assert reply["id"] == 7
    result = reply["result"]
    return json.loads(result["content"][0]["text"]), result["isError"]


def test_handshake_and_tool_list(server):
    mcp, _ = server
    reply = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t"}}})
    assert reply["result"]["protocolVersion"] == "2025-03-26"
    assert reply["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [tool["name"] for tool in mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
    assert names == [tool["name"] for tool in TOOLS]
    unknown = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
    assert unknown["error"]["code"] == -32601


def test_no_tool_can_change_anything():
    words = " ".join(tool["name"] for tool in TOOLS)
    for verb in ("approve", "send", "edit", "delete", "run", "watch", "sync"):
        assert verb not in words


def test_accounts_brief_and_draft_carry_sources(server):
    mcp, client = server
    campaign_id = campaign_run(client)
    top, error = call(mcp, "top_accounts", campaign_id=campaign_id, limit=2)
    assert not error and len(top["accounts"]) == 2
    first = top["accounts"][0]
    assert first["score"] >= top["accounts"][1]["score"]

    brief, error = call(mcp, "account_brief", name=first["name"])
    assert not error and brief["simulated"] is True
    assert brief["signals"] and all(source["url"].startswith("https://") for signal in brief["signals"] for source in signal["sources"])
    assert brief["next_step"]["next_step"]

    draft, error = call(mcp, "draft", account_id=first["id"], channel="email")
    assert not error and draft["body"].startswith("Subject:")
    assert any(line["from"] == "evidence" and line["source"]["url"] for line in draft["lines"])

    campaigns, _ = call(mcp, "list_campaigns")
    assert any(item["id"] == campaign_id for item in campaigns["campaigns"])


def test_recent_changes_after_a_second_run(server):
    mcp, client = server
    campaign_id = campaign_run(client)
    workflow = client.app.state.workflow
    run = workflow.enqueue(campaign_id)
    workflow.execute(run.id)
    changes, error = call(mcp, "recent_changes", campaign_id=campaign_id)
    assert not error
    kinds = {(item["account"], item["kind"]) for item in changes["changes"]}
    assert ("Harbor Ledger", "new signal") in kinds
    assert all(item["sources"] for item in changes["changes"])


def test_bad_input_is_a_tool_error_not_a_crash(server):
    mcp, _ = server
    result, error = call(mcp, "account_brief", account_id="missing")
    assert error and result["error"] == "Not found."
    result, error = call(mcp, "account_brief")
    assert error and "account_id or name" in result["error"]
    result, error = call(mcp, "top_accounts", surprise=True)
    assert error and "surprise" in result["error"]
    reply = mcp.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "approve_everything"}})
    assert reply["error"]["code"] == -32602


def test_stdio_loop_answers_each_request_on_its_own_line(server):
    mcp, _ = server
    reader = io.StringIO(
        '{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
        '\n'
        'not json\n'
        '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    )
    writer = io.StringIO()
    serve(mcp, reader, writer)
    replies = [json.loads(line) for line in writer.getvalue().splitlines()]
    assert [reply.get("id") for reply in replies] == [1, None, 2]
    assert replies[0]["result"] == {} and replies[1]["error"]["code"] == -32700


def test_workspace_setting_reaches_every_request(monkeypatch):
    from signalops import mcp_server

    seen = {}

    class Recorder:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(mcp_server.httpx, "Client", Recorder)
    monkeypatch.setattr(mcp_server, "serve", lambda server: None)
    monkeypatch.setenv("SIGNALOPS_WORKSPACE", "client-123")
    mcp_server.main()
    assert seen["headers"] == {"X-SignalOps-Workspace": "client-123"}
    monkeypatch.setenv("SIGNALOPS_WORKSPACE", "")
    mcp_server.main()
    assert seen["headers"] == {}
