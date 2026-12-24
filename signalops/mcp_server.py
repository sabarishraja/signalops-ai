"""A read-only MCP server, so an assistant can ask what SignalOps found, with sources.

Run it next to a SignalOps server:  python -m signalops.mcp_server  (SIGNALOPS_URL, default http://127.0.0.1:8784;
SIGNALOPS_WORKSPACE, a workspace id, default the default workspace; SIGNALOPS_API_KEY, a viewer key from the Team page,
when the server has accounts)

It speaks MCP over stdio (newline-delimited JSON-RPC 2.0) and calls the SignalOps HTTP API. Every tool reads; none
approves, edits or sends anything, so approval stays with a person in the app. Answers carry source URLs so the
assistant can cite them.
"""

import json
import os
import sys
from collections.abc import Callable
from typing import Any

import httpx

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER = {"name": "signalops", "version": "1.0.0"}
LIMIT = 25

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_campaigns",
        "description": "List SignalOps campaigns with their mode, seller profile and whether they are watched.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "top_accounts",
        "description": "Accounts ranked by fit score, with priority, the suggested product and the strongest buying signal.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "string", "description": "Only accounts from this campaign."},
                "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": LIMIT, "default": 10},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "account_brief",
        "description": "One account's buying signals with their source URLs, the product hypothesis, the roles to "
                       "contact, the score breakdown and the recommended next step.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "name": {"type": "string", "description": "Account name, used when account_id is not known."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "recent_changes",
        "description": "New signals and new sources found by monitoring since the previous check, newest first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "string"},
                "unread_only": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "minimum": 1, "maximum": LIMIT, "default": 10},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "draft",
        "description": "An outreach draft for an account and channel, with its review status and where each line comes "
                       "from (a source, a seller claim, a question, or nothing). Drafts are never sent from here.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "channel": {"type": "string", "enum": ["email", "linkedin", "cold_call", "follow_up", "objections", "handoff"],
                            "default": "email"},
            },
            "required": ["account_id"],
            "additionalProperties": False,
        },
    },
]


class ToolError(Exception):
    """A problem the assistant should see as a tool result, not a protocol error."""


class SignalOps:
    def __init__(self, http: Any) -> None:
        self.http = http

    def get(self, path: str, **params: Any) -> Any:
        try:
            response = self.http.get(path, params={key: value for key, value in params.items() if value is not None})
        except httpx.HTTPError as exc:
            raise ToolError("SignalOps is not reachable. Start it, or set SIGNALOPS_URL.") from exc
        if response.status_code == 401:
            raise ToolError("SignalOps needs a valid key. Make a viewer key on the Team page and set SIGNALOPS_API_KEY.")
        if response.status_code == 404:
            raise ToolError("Not found.")
        if not response.is_success:
            raise ToolError(f"SignalOps returned HTTP {response.status_code}.")
        return response.json()

    # ---- Tools -----------------------------------------------------------------------------

    def list_campaigns(self) -> dict[str, Any]:
        watched = {item["campaign_id"]: item for item in self.get("/api/watches")}
        return {"campaigns": [
            {"id": item["id"], "name": item["name"], "mode": item["mode"], "seller_profile": item["seller_profile"],
             "watch": ({"every_hours": watched[item["id"]]["interval_hours"], "next_check": watched[item["id"]]["next_at"]}
                       if item["id"] in watched else None)}
            for item in self.get("/api/campaigns")
        ]}

    def top_accounts(self, campaign_id: str | None = None, priority: str | None = None, limit: int = 10) -> dict[str, Any]:
        rows = self.get("/api/accounts", campaign_id=campaign_id)
        if priority:
            rows = [row for row in rows if row["priority"] == priority]
        return {"accounts": [
            {key: row[key] for key in ("id", "name", "domain", "mode", "score", "priority", "product", "strongest_signal")}
            for row in rows[: _limit(limit)]
        ]}

    def account_brief(self, account_id: str | None = None, name: str | None = None) -> dict[str, Any]:
        if not account_id:
            if not name:
                raise ToolError("Give account_id or name.")
            matches = [row for row in self.get("/api/accounts") if name.casefold() in row["name"].casefold()]
            if not matches:
                raise ToolError(f"No account matches {name!r}.")
            if len(matches) > 1 and not any(row["name"].casefold() == name.casefold() for row in matches):
                return {"ambiguous": [{"id": row["id"], "name": row["name"], "domain": row["domain"]} for row in matches[:LIMIT]]}
            account_id = next((row["id"] for row in matches if row["name"].casefold() == name.casefold()), matches[0]["id"])
        account = self.get(f"/api/accounts/{account_id}")
        sources = {item["id"]: item for item in account["evidence"]}
        return {
            "name": account["name"], "domain": account["domain"], "mode": account["mode"],
            "simulated": account["mode"] == "demo",
            "score": account["score"], "priority": account["priority"],
            "signals": [
                {"category": signal["category"], "relevance": signal["relevance"], "confidence": signal["confidence"],
                 "recency": signal["recency"], "explanation": signal["explanation"],
                 "sources": [_source(sources[item]) for item in signal["evidence_ids"] if item in sources]}
                for signal in account["signals"]
            ],
            "products": [
                {"product": item["product"], "problem": item["problem"], "question": item["questions"][0] if item["questions"] else None,
                 "disqualifier": item["disqualifiers"][0] if item["disqualifiers"] else None}
                for item in account["recommendations"]
            ],
            "contact_roles": [{"role": item["role"], "angle": item["angle"]} for item in account["personas"]],
            "score_breakdown": [{"part": item["label"], "points": item["points"], "max": item["max"], "why": item["reason"]}
                                for item in account["score_breakdown"]],
            "next_step": account["action"],
            "drafts": [{"channel": item["channel"], "status": item["status"]} for item in account["drafts"]],
        }

    def recent_changes(self, campaign_id: str | None = None, unread_only: bool = False, limit: int = 10) -> dict[str, Any]:
        alerts = self.get("/api/alerts", campaign_id=campaign_id, unread=unread_only or None)[: _limit(limit)]
        accounts: dict[str, dict[str, Any]] = {}
        result = []
        for alert in alerts:
            if alert["account_id"] not in accounts:
                try:
                    accounts[alert["account_id"]] = self.get(f"/api/accounts/{alert['account_id']}")
                except ToolError:
                    accounts[alert["account_id"]] = {"evidence": []}
            sources = {item["id"]: item for item in accounts[alert["account_id"]]["evidence"]}
            result.append({
                "kind": "new signal" if alert["kind"] == "new_signal" else "new source",
                "account": alert["account_name"], "account_id": alert["account_id"], "category": alert["category"],
                "explanation": alert["explanation"], "found_at": alert["created_at"], "read": alert["read"],
                "sources": [_source(sources[item]) for item in alert["evidence_ids"] if item in sources],
            })
        return {"changes": result, "note": "The first check of an account sets a baseline, so it raises no changes."}

    def draft(self, account_id: str, channel: str = "email") -> dict[str, Any]:
        account = self.get(f"/api/accounts/{account_id}")
        draft = next((item for item in account["drafts"] if item["channel"] == channel), None)
        if draft is None:
            raise ToolError(f"{account['name']} has no {channel} draft yet. Run its campaign first.")
        sources = {item["id"]: item for item in account["evidence"]}
        return {
            "account": account["name"], "channel": channel, "status": draft["status"], "version": draft["version"],
            "review": {"status": draft["review"]["status"], "issues": draft["review"]["issues"]},
            "body": draft["body"],
            "lines": [
                {"text": line["text"], "from": line["kind"],
                 "source": _source(sources[line["evidence_id"]]) if line.get("evidence_id") in sources else None}
                for line in draft["review"]["lines"]
            ],
            "note": "Read-only. A person reviews and approves drafts in the SignalOps app.",
        }


def _limit(value: Any) -> int:
    try:
        return max(1, min(LIMIT, int(value)))
    except (TypeError, ValueError):
        return 10


def _source(item: dict[str, Any]) -> dict[str, Any]:
    return {"title": item["title"], "url": item["url"], "published_at": item.get("published_at"),
            "simulated": item.get("simulated", False)}


class Server:
    def __init__(self, signalops: SignalOps) -> None:
        self.signalops = signalops
        self.handlers: dict[str, Callable[..., dict[str, Any]]] = {
            tool["name"]: getattr(signalops, tool["name"]) for tool in TOOLS
        }

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """One JSON-RPC message in, one response out (None for notifications)."""
        method, request_id = message.get("method"), message.get("id")
        if request_id is None:
            return None  # Notifications, such as notifications/initialized, get no reply.
        try:
            result = self.dispatch(method, message.get("params") or {})
        except ProtocolError as exc:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": exc.code, "message": str(exc)}}
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def dispatch(self, method: Any, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            requested = params.get("protocolVersion")
            return {
                "protocolVersion": requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER,
                "instructions": "Read-only access to SignalOps account research. Cite the source URLs in answers. "
                                "Accounts in demo mode are fictional and their sources are simulated.",
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            name = params.get("name")
            if name not in self.handlers:
                raise ProtocolError(-32602, f"Unknown tool: {name}")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise ProtocolError(-32602, "Tool arguments must be an object.")
            allowed = set(next(tool for tool in TOOLS if tool["name"] == name)["inputSchema"]["properties"])
            unknown = set(arguments) - allowed
            if unknown:
                return _text({"error": "Unknown argument(s): " + ", ".join(sorted(unknown))}, error=True)
            try:
                return _text(self.handlers[name](**arguments))
            except ToolError as exc:
                return _text({"error": str(exc)}, error=True)
            except TypeError:
                return _text({"error": "Missing or invalid arguments."}, error=True)
        raise ProtocolError(-32601, f"Method not found: {method}")


class ProtocolError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _text(payload: dict[str, Any], error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=1)}], "isError": error}


def serve(server: Server, reader: Any = sys.stdin, writer: Any = sys.stdout) -> None:
    for raw in reader:
        if not raw.strip():
            continue
        try:
            message = json.loads(raw)
        except ValueError:
            reply: dict[str, Any] | None = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = server.handle(message) if isinstance(message, dict) else {
                "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        if reply is not None:
            writer.write(json.dumps(reply, ensure_ascii=False) + "\n")
            writer.flush()


def main() -> None:
    base = os.getenv("SIGNALOPS_URL", "http://127.0.0.1:8784").rstrip("/")
    # MCP messages are UTF-8; Windows pipes otherwise default to the legacy code page.
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    # SIGNALOPS_WORKSPACE picks a client workspace; without it the assistant reads the default workspace.
    workspace = os.getenv("SIGNALOPS_WORKSPACE", "").strip()
    headers = {"X-SignalOps-Workspace": workspace} if workspace else {}
    key = os.getenv("SIGNALOPS_API_KEY", "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key
    with httpx.Client(base_url=base, timeout=20, trust_env=False, headers=headers) as http:
        serve(Server(SignalOps(http)))


if __name__ == "__main__":
    main()
