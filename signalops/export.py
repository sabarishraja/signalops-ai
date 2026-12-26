"""Shapes of the exported files."""

import csv
import io
import re

from fastapi.responses import Response

from .models import Account, Channel, Contact

EXPORT_FIELDS = (
    "campaign_id", "account_id", "account", "domain", "mode", "score", "priority", "channel",
    "status", "approved_at", "body", "evidence_ids", "evidence_urls",
)


SEQUENCER_FIELDS = (
    "email", "first_name", "last_name", "company_name", "website", "suggested_role", "fit_score", "email_subject",
    "email_body", "follow_up_subject", "follow_up_body", "linkedin_message", "source_urls", "mode",
)


SEQUENCER_CHANNELS: tuple[Channel, ...] = ("email", "follow_up", "linkedin")


def split_subject(body: str) -> tuple[str, str]:
    first, _, rest = body.partition("\n")
    return (first[8:].strip(), rest.strip()) if first.startswith("Subject:") else ("", body)


GREETING = re.compile(r"\A(Hi|Hello|Hey) (?:team|there),")


def greet(body: str, contact: Contact | None) -> str:
    """Open with the chosen person's first name instead of "Hi team,". A greeting that someone rewrote stays as it is."""
    name = " ".join(contact.first_name.split()) if contact else ""
    return GREETING.sub(lambda found: f"{found[1]} {name},", body) if name else body


def sequencer_row(account: Account, contact: Contact | None = None) -> dict[str, str | int | None] | None:
    """One row per account, as sequencers import it. Contact fields are empty until a person chooses a contact:
    SignalOps never guesses one."""
    approved = {draft.channel: draft for draft in account.drafts if draft.status == "approved"}
    used = [approved[key] for key in SEQUENCER_CHANNELS if key in approved]
    if not used:
        return None
    subject, body = split_subject(approved["email"].body) if "email" in approved else ("", "")
    next_subject, next_body = split_subject(approved["follow_up"].body) if "follow_up" in approved else ("", "")
    cited = {item for draft in used for item in draft.evidence_ids}
    return {
        "email": contact.email if contact else "", "first_name": contact.first_name if contact else "",
        "last_name": contact.last_name if contact else "", "company_name": account.name, "website": account.domain,
        "suggested_role": account.action.persona if account.action else None, "fit_score": account.score,
        "email_subject": subject, "email_body": greet(body, contact), "follow_up_subject": next_subject, "follow_up_body": greet(next_body, contact),
        "linkedin_message": approved["linkedin"].body if "linkedin" in approved else "",
        "source_urls": " | ".join(item.url for item in account.evidence if item.id in cited), "mode": account.mode,
    }


def csv_file(fields: tuple[str, ...], rows: list[dict[str, str | int | None]], headers: dict[str, str]) -> Response:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows({key: csv_value(value) for key, value in row.items()} for row in rows)
    return Response(output.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)


def csv_value(value: str | int | None) -> str | int | None:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    if isinstance(value, str) and value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def slug(name: str) -> str:
    """A workspace's name as part of a file name, so exports for different clients don't collide."""
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:40] or "workspace"
