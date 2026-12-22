"""HubSpot sync: an approved draft becomes a note, with its sources, on the account's company record.

Configured by the operator (HUBSPOT_TOKEN, a private-app token with company read and write scopes), never by visitors,
and off in public demo mode. Only live-research accounts are sent: demo companies are fictional and would pollute a
real CRM. The company is found by domain, or created; each approved draft version is sent once.
"""

import html
import logging
import os
import threading
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import agents
from .models import Account, CrmSync, Draft, now

LOG = logging.getLogger("signalops.crm")
API = "https://api.hubapi.com"
TIMEOUT = 10.0
NOTE_TO_COMPANY = 190  # HubSpot-defined association type: note → company.


class CrmError(Exception):
    """HubSpot refused or could not be reached. The message is safe to show."""


def note_body(account: Account, draft: Draft) -> str:
    """HubSpot notes take simple HTML. Every value is escaped; only https source links are kept."""
    sources = {item.id: item for item in account.evidence}
    traced, claims = agents.coverage(draft.review.lines)
    channel = draft.channel.replace("_", " ").capitalize()
    links = ""
    for item in draft.evidence_ids:
        source = sources.get(item)
        if source is None or not source.url.startswith("https://"):
            continue
        dated = f" ({html.escape(source.published_at[:10])})" if source.published_at else ""
        links += f'<li><a href="{html.escape(source.url)}">{html.escape(source.title)}</a>{dated}</li>'
    body = "<br>".join(html.escape(line) for line in draft.body.splitlines())
    signal = f" · strongest signal: {html.escape(account.strongest_signal)}" if account.strongest_signal else ""
    return (
        f"<p><strong>SignalOps: {html.escape(channel)} draft approved</strong> · fit {account.score}/100, "
        f"{html.escape(account.priority)} priority{signal}</p>"
        f"<p>{body}</p>"
        f"<p>{traced}/{claims} claim lines trace to a source or a seller claim.</p>"
        + (f"<p>Sources:</p><ul>{links}</ul>" if links else "")
    )


@dataclass
class HubSpot:
    token: str
    base_url: str = API
    transport: httpx.BaseTransport | None = None
    last_status: str | None = None
    last_at: str | None = None
    last_error: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def from_env(cls) -> "HubSpot | None":
        token = os.getenv("HUBSPOT_TOKEN", "").strip()
        return cls(token=token) if token else None

    def status(self) -> dict[str, Any]:
        return {"configured": True, "last_status": self.last_status, "last_at": self.last_at, "last_error": self.last_error}

    def _request(self, client: httpx.Client, method: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = client.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise CrmError("HubSpot could not be reached. Try again later.") from exc
        if response.status_code == 401:
            raise CrmError("HubSpot rejected the token. Check the workspace's HubSpot token or HUBSPOT_TOKEN.")
        if response.status_code == 403:
            raise CrmError("The HubSpot token lacks a scope. Give the private app company read and write access.")
        if response.status_code == 429:
            raise CrmError("HubSpot rate limit reached. Try again in a minute.")
        if not response.is_success:
            raise CrmError(f"HubSpot returned HTTP {response.status_code}.")
        try:
            data = response.json()
        except ValueError as exc:
            raise CrmError("HubSpot returned an unreadable response.") from exc
        if not isinstance(data, dict):
            raise CrmError("HubSpot returned an unexpected response.")
        return data

    def company(self, client: httpx.Client, account: Account) -> tuple[str, bool]:
        """(company id, created): the existing company with this domain, or a new one."""
        found = self._request(client, "POST", "/crm/v3/objects/companies/search", {
            "filterGroups": [{"filters": [{"propertyName": "domain", "operator": "EQ", "value": account.domain}]}],
            "properties": ["name", "domain"], "limit": 1,
        })
        results = found.get("results") or []
        if results and isinstance(results[0], dict) and results[0].get("id"):
            return str(results[0]["id"]), False
        created = self._request(client, "POST", "/crm/v3/objects/companies", {
            "properties": {"name": account.name, "domain": account.domain},
        })
        if not created.get("id"):
            raise CrmError("HubSpot did not return the new company's id.")
        return str(created["id"]), True

    def sync(self, account: Account, draft: Draft, company_id: str | None = None) -> CrmSync:
        """Send one approved draft. company_id, from an earlier sync of this account, skips the lookup: HubSpot's
        search lags new records, so a second lookup soon after a create would make a duplicate company."""
        if account.mode != "live":
            raise CrmError("Demo accounts are fictional and are never sent to a CRM.")
        if draft.status != "approved":
            raise CrmError("Only approved drafts are sent to HubSpot.")
        if account.domain.endswith(".invalid"):
            raise CrmError("This account has no verified domain to match in HubSpot.")
        headers = {"Authorization": f"Bearer {self.token}", "User-Agent": "SignalOps-CRM/1"}
        try:
            with httpx.Client(base_url=self.base_url, headers=headers, timeout=TIMEOUT, transport=self.transport,
                              trust_env=False) as client:
                created = False
                if not company_id:
                    company_id, created = self.company(client, account)
                note = self._request(client, "POST", "/crm/v3/objects/notes", {
                    "properties": {"hs_timestamp": draft.approved_at or now(), "hs_note_body": note_body(account, draft)},
                    "associations": [{
                        "to": {"id": company_id},
                        "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": NOTE_TO_COMPANY}],
                    }],
                })
        except CrmError as exc:
            self._record("failed", str(exc))
            raise
        if not note.get("id"):
            self._record("failed", "HubSpot did not return the note's id.")
            raise CrmError("HubSpot did not return the note's id.")
        self._record("synced", None)
        return CrmSync(draft_id=draft.id, version=draft.version, account_id=account.id, company_id=company_id,
                       company_created=created, note_id=str(note["id"]), synced_at=now())

    def _record(self, status: str, error: str | None) -> None:
        with self._lock:
            self.last_status, self.last_at, self.last_error = status, now(), error
        if error:
            LOG.warning("HubSpot sync failed: %s", error)
