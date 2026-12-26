"""People to write to: Hunter's Domain Search and Discover, and fictional contacts for sample accounts.

Hunter's answer is data from outside: every field is checked, and what does not fit is dropped. SignalOps never works out
an address from a name or a pattern, never stores a phone number, and never logs or returns the key.
"""

import hashlib
import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal
from urllib.parse import quote
from uuid import uuid4

import httpx

from .models import Account, Contact, ContactSource, normal_email, now
from .providers import ProviderError, normalize_domain, parse_public_url

API = "https://api.hunter.io/v2"
TIMEOUT = 10.0
MAX_ANSWER = 1_000_000
MAX_PEOPLE = 5
MAX_PAGES = 5  # Kept for each person. Hunter lists up to 20.
ADDRESS = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-z0-9.-]+")
LINKEDIN = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([\w%-]{2,100})/?(?:[?#].*)?|([\w%-]{2,100})", re.IGNORECASE)
DOMAIN = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})")
STATUSES: dict[str, Literal["valid", "accept_all", "unknown", "invalid"]] = {
    "valid": "valid", "accept_all": "accept_all", "invalid": "invalid"}


class ContactError(ProviderError):
    """Hunter refused or could not be reached. The message is safe to show, and `status` is what a route answers."""

    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status


def text(value: Any, limit: int = 120) -> str:
    """One line of plain text, without control or direction-changing characters."""
    if not isinstance(value, str):
        return ""
    return " ".join("".join(char if char.isprintable() else " " for char in value[:limit * 4]).split())[:limit]


def day(value: Any) -> str | None:
    try:
        return date.fromisoformat(value[:10]).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def linkedin_url(value: Any) -> str:
    """A profile address built from the handle Hunter returned, so it can lead nowhere but LinkedIn."""
    found = LINKEDIN.fullmatch(value.strip()) if isinstance(value, str) and len(value) <= 300 else None
    return "https://www.linkedin.com/in/" + quote(found[1] or found[2], safe="%") if found else ""


def suppression_value(value: str) -> str:
    """One spelling of an address or a bare domain. Raises ValueError for anything else."""
    local, at, domain = value.strip().lower().rpartition("@")
    try:
        domain = domain.rstrip(".").encode("idna").decode("ascii")
        if at:
            return normal_email(local + "@" + domain)
    except ValueError:  # UnicodeError is one.
        domain = ""
    domain = domain.removeprefix("www.")
    if not DOMAIN.fullmatch(domain):
        raise ValueError("Enter an email address or a domain, for example name@company.com or company.com.")
    return domain


def role_for(title: str, roles: Sequence[str]) -> str:
    """The suggested role that shares the most words with a title. "" when none shares any."""
    def words(value: str) -> set[str]:
        return set(re.findall(r"\w+", value.casefold())) - {"of", "the", "and", "for"}

    best = max(roles, key=lambda role: len(words(role) & words(title)), default="")
    return best if words(best) & words(title) else ""


@dataclass
class Hunter:
    key: str = field(repr=False)
    base_url: str = API
    transport: httpx.BaseTransport | None = None

    def _request(self, method: str, path: str, params: dict[str, str | int] | None = None, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Hunter's answer to one request, sent again at most once when Hunter fails or cannot be reached."""
        for attempt in range(2):
            deadline = time.monotonic() + TIMEOUT * 2
            try:
                with httpx.Client(timeout=TIMEOUT, transport=self.transport, trust_env=False,
                                  headers={"X-API-KEY": self.key, "User-Agent": "SignalOps-Contacts/1"}) as client:
                    with client.stream(method, self.base_url + path, params=params, json=body) as response:
                        if response.status_code >= 500 and attempt == 0:
                            time.sleep(0.35)
                            continue
                        answer = bytearray()
                        for chunk in response.iter_bytes():
                            answer.extend(chunk)
                            if len(answer) > MAX_ANSWER:
                                raise ContactError("Hunter returned too much data.")
                            if time.monotonic() > deadline:
                                raise ContactError("Hunter took too long to answer. Try again later.")
                        status = response.status_code
            except httpx.TransportError as exc:
                # Only when Hunter cannot have got the request: a lost answer may already have been charged for.
                if attempt == 0 and isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
                    time.sleep(0.35)
                    continue
                if not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
                    raise ContactError("Hunter’s answer did not arrive. The search may have used credits, so check your Hunter account before trying again.") from None
                raise ContactError("Hunter could not be reached. Try again later.") from None
            except ContactError:
                raise
            except (httpx.HTTPError, ValueError):  # A key that cannot be a header is a ValueError that quotes it.
                raise ContactError("Hunter could not be asked. Check the Hunter key in Settings.", 409) from None
            try:
                data = json.loads(answer)
            except (ValueError, RecursionError):
                data = None
            if not 200 <= status < 300:
                raise refusal(status, data)
            if not isinstance(data, dict):
                raise ContactError("Hunter returned an unreadable answer.")
            return data
        raise ContactError("Hunter could not be reached. Try again later.")

    def people(self, account: Account, roles: Sequence[str]) -> list[Contact]:
        """Up to five people at the account's domain whose titles match these roles. It spends the customer's credits, so
        it never widens the search by itself."""
        titles = ",".join(filter(None, (text(role.replace(",", " "), 80) for role in roles)))
        data = self._request("GET", "/domain-search", {
            "domain": account.domain, "job_titles": titles, "type": "personal", "limit": MAX_PEOPLE, "required_field": "full_name",
        }).get("data")
        rows = data.get("emails") if isinstance(data, dict) else None
        found: dict[str, Contact] = {}
        for row in rows if isinstance(rows, list) else []:
            contact = read_person(row, account, roles)
            if contact and contact.email not in found and len(found) < MAX_PEOPLE:
                found[contact.email] = contact
        return list(found.values())

    def discover(self, query: str, limit: int) -> list[tuple[str, str]]:
        """(domain, name) of companies that match a description. Hunter does not charge for this."""
        rows = self._request("POST", "/discover", body={"query": text(query, 400), "limit": limit}).get("data")
        found: dict[str, str] = {}
        for row in rows[:limit] if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not isinstance(row.get("domain"), str):
                continue
            try:
                domain = normalize_domain(row["domain"])
                parse_public_url(f"https://{domain}/")
            except ProviderError:
                continue
            if DOMAIN.fullmatch(domain):
                found.setdefault(domain, text(row.get("organization"), 100) or domain)
        return list(found.items())


def refusal(status: int, data: Any) -> ContactError:
    """What went wrong, in our words. Hunter's own text is never passed on."""
    errors = data.get("errors") if isinstance(data, dict) else None
    ids = {item.get("id") for item in errors if isinstance(item, dict) and isinstance(item.get("id"), str)} if isinstance(errors, list) else set()
    if status == 401:
        return ContactError("Hunter rejected the key. Check the Hunter key in Settings.", 409)
    if status == 403 and "no_discover_access" in ids:
        return ContactError("Your Hunter plan does not include finding companies.", 409)
    if status == 403:
        return ContactError("Hunter is getting too many requests. Try again in a minute.")
    if status == 429:
        return ContactError("Your Hunter plan has no searches left for this period.", 409)
    if status == 451:
        return ContactError("Hunter cannot share this: the person asked for their data not to be processed. Nothing was stored.", 409)
    if status == 400:
        return ContactError("Hunter could not use this search. Check the account's domain and suggested roles.")
    return ContactError(f"Hunter returned HTTP {status}. Try again later.")


def read_person(row: Any, account: Account, roles: Sequence[str]) -> Contact | None:
    """One entry of Hunter's answer, or None when it is not a person's address at the account's own domain."""
    if not isinstance(row, dict) or row.get("type") != "personal" or not isinstance(row.get("value"), str):
        return None
    try:
        email = normal_email(row["value"])
    except ValueError:
        return None
    if not ADDRESS.fullmatch(email) or not ("." + email.rpartition("@")[2]).endswith("." + account.domain):
        return None
    verification = row.get("verification")
    checked: dict[str, Any] = verification if isinstance(verification, dict) else {}
    status = checked.get("status")
    confidence = row.get("confidence")
    title = text(row.get("position"))
    pages: list[ContactSource] = []
    for item in row["sources"][:20] if isinstance(row.get("sources"), list) else []:
        if len(pages) == MAX_PAGES or not isinstance(item, dict) or not isinstance(item.get("uri"), str):
            continue
        try:
            parse_public_url(item["uri"])
        except ProviderError:
            continue
        pages.append(ContactSource(url=item["uri"], seen_on=day(item.get("last_seen_on")) or day(item.get("extracted_on"))))
    return Contact(
        id=str(uuid4()), account_id=account.id, provider="hunter", email=email, title=title,
        first_name=text(row.get("first_name"), 80), last_name=text(row.get("last_name"), 80),
        confidence=confidence if type(confidence) is int and 0 <= confidence <= 100 else None,
        verification=STATUSES.get(status, "unknown") if isinstance(status, str) else "unknown", verified_on=day(checked.get("date")),
        linkedin=linkedin_url(row.get("linkedin")), role=role_for(title, roles), sources=pages, found_at=now(),
    )


FIRST_NAMES = ("Ana", "Tomas", "Priya", "Marcus", "Ingrid", "Kenji", "Leila", "Owen", "Sofia", "Daniel", "Amara", "Felix")
LAST_NAMES = ("Silva", "Novak", "Raman", "Bell", "Larsen", "Mori", "Haddad", "Price", "Costa", "Weber", "Okafor", "Lind")


def sample_people(account: Account) -> list[Contact]:
    """One fictional person for each suggested role, the same every time, at the account's reserved domain."""
    seed = int(hashlib.sha256(account.domain.encode()).hexdigest()[:8], 16)
    people = []
    for index, persona in enumerate(account.personas[:3]):
        first = FIRST_NAMES[(seed + index) % len(FIRST_NAMES)]
        last = LAST_NAMES[(seed // len(FIRST_NAMES) + index) % len(LAST_NAMES)]
        people.append(Contact(
            id=str(uuid4()), account_id=account.id, provider="sample", first_name=first, last_name=last, title=persona.role,
            email=f"{first}.{last}@{account.domain}".lower(), role=persona.role, found_at=now(),
        ))
    return people


def linkedin_searches(account: Account) -> list[dict[str, str]]:
    """Links to LinkedIn's own people search, for a person to open. SignalOps never fetches them."""
    if account.mode == "demo":
        return []
    return [{"role": item.role, "url": "https://www.linkedin.com/search/results/people/?keywords=" + quote(f"{account.name} {item.role}", safe="")}
            for item in account.personas]
