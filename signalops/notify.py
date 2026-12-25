"""Outbound webhook: send approved drafts, with their sources, to Slack, n8n, Zapier, Clay or any HTTPS endpoint.

Configured by the operator (SIGNALOPS_WEBHOOK_URL, optional SIGNALOPS_WEBHOOK_SECRET), never by visitors, and
off in public demo mode. Delivery runs after the response, retries once, and never blocks an approval.
"""

import hashlib
import hmac
import json
import logging
import os
import threading
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import agents
from .models import Account, Alert, Draft, Workspace, now
from .providers import ProviderError, post_public

LOG = logging.getLogger("signalops.notify")
TIMEOUT = 5.0


@dataclass
class Webhook:
    url: str
    secret: str = ""
    public_only: bool = False  # Saved through the app: its host must still resolve to a public address at delivery.
    last_status: str | None = None
    last_at: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def from_env(cls) -> "Webhook | None":
        url = os.getenv("SIGNALOPS_WEBHOOK_URL", "").strip()
        if not url:
            return None
        if urlsplit(url).scheme != "https":
            raise ValueError("SIGNALOPS_WEBHOOK_URL must use https.")
        return cls(url=url, secret=os.getenv("SIGNALOPS_WEBHOOK_SECRET", "").strip())

    @property
    def slack(self) -> bool:
        return urlsplit(self.url).hostname == "hooks.slack.com"

    def status(self) -> dict[str, Any]:
        return {"configured": True, "last_status": self.last_status, "last_at": self.last_at}

    def send(self, event: dict[str, Any]) -> bool:
        payload = {"text": slack_text(event)} if self.slack else event
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "SignalOps-Webhook/1"}
        if self.secret:
            headers["X-SignalOps-Signature"] = "sha256=" + hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        delivered = False
        for _ in range(2):  # One retry.
            try:
                if self.public_only:
                    status = post_public(self.url, raw, headers, TIMEOUT)
                else:
                    status = httpx.post(self.url, content=raw, headers=headers, timeout=TIMEOUT).status_code
                if 200 <= status < 300:
                    delivered = True
                    break
            except (httpx.HTTPError, ProviderError):
                continue
        with self._lock:
            self.last_status = "delivered" if delivered else "failed"
            self.last_at = now()
        if not delivered:
            LOG.warning("Webhook delivery failed for event %s.", event.get("event"))
        return delivered


def _workspace(workspace: Workspace | None) -> dict[str, Any]:
    """Which client workspace an event came from, so one endpoint can route several clients' events."""
    return {"workspace": {"id": workspace.id, "name": workspace.name}} if workspace else {}


def draft_event(account: Account, draft: Draft, workspace: Workspace | None = None) -> dict[str, Any]:
    sources = {item.id: item for item in account.evidence}
    traced, claims = agents.coverage(draft.review.lines)
    return {
        "event": "draft.approved",
        "at": draft.approved_at or now(),
        **_workspace(workspace),
        "account": {
            "name": account.name, "domain": account.domain, "score": account.score, "priority": account.priority,
            "product": account.product, "strongest_signal": account.strongest_signal,
        },
        "draft": {
            "id": draft.id, "channel": draft.channel, "body": draft.body, "version": draft.version,
            "lines_traced": traced, "claim_lines": claims,
            "sources": [
                {"title": sources[item].title, "url": sources[item].url, "published_at": sources[item].published_at}
                for item in draft.evidence_ids if item in sources
            ],
        },
    }


def alerts_event(campaign_name: str, alerts: list[Alert], accounts: dict[str, Account],
                 workspace: Workspace | None = None) -> dict[str, Any]:
    """One event per monitoring run that found changes, with each change's new sources."""
    rows = []
    for alert in alerts:
        account = accounts.get(alert.account_id)
        sources = {item.id: item for item in account.evidence} if account else {}
        rows.append({
            "kind": alert.kind, "category": alert.category, "explanation": alert.explanation,
            "account": {"name": alert.account_name, "domain": alert.account_domain},
            "sources": [
                {"title": sources[item].title, "url": sources[item].url, "published_at": sources[item].published_at}
                for item in alert.evidence_ids if item in sources
            ],
        })
    return {"event": "signals.new", "at": now(), **_workspace(workspace), "campaign": campaign_name, "alerts": rows}


def _slack_workspace(event: dict[str, Any]) -> str:
    workspace = event.get("workspace")
    return f" · {workspace['name']}" if workspace else ""


def slack_text(event: dict[str, Any]) -> str:
    if event.get("event") == "signals.new":
        lines = [f"*{len(event['alerts'])} change(s) in {event['campaign']}*{_slack_workspace(event)}"]
        for row in event["alerts"]:
            kind = "New signal" if row["kind"] == "new_signal" else "New source"
            links = ", ".join(f"<{item['url']}|{item['title']}>" for item in row["sources"]) or "no source link"
            lines.append(f"• {kind}: {row['category']} at {row['account']['name']} ({row['account']['domain']}) · {links}")
        return "\n".join(lines)
    if event.get("event") != "draft.approved":
        return "SignalOps webhook test: the connection works."
    account, draft = event["account"], event["draft"]
    sources = "\n".join(f"• <{item['url']}|{item['title']}>" for item in draft["sources"]) or "• No sources"
    return (
        f"*{draft['channel'].replace('_', ' ').title()} approved for {account['name']}*{_slack_workspace(event)} "
        f"({account['domain']}) · "
        f"score {account['score']}, {account['priority']} priority\n"
        f"{draft['lines_traced']}/{draft['claim_lines']} claim lines traced\n```{draft['body']}```\nSources:\n{sources}"
    )
