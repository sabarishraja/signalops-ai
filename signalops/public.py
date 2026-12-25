"""Public demo mode: daily live-run limits, hashed visitor identity and ownership.

With SIGNALOPS_PUBLIC unset, none of this applies and the app behaves as a local tool.
"""

import hashlib
import os
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import Request

from .store import Store

if TYPE_CHECKING:
    from .workflow import Workflow

LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]", "testserver"]
SITE = "*"  # The usage row that counts every visitor.


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().casefold() in ("1", "true", "yes", "on")


def _number(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


def allowed_hosts() -> list[str]:
    value = os.getenv("SIGNALOPS_ALLOWED_HOSTS", "")
    hosts = [host.strip() for host in value.split(",") if host.strip()]
    return hosts or list(LOCAL_HOSTS)


@dataclass(frozen=True)
class PublicConfig:
    enabled: bool
    visitor_daily: int
    site_daily: int
    trust_proxy: bool
    salt: str
    max_concurrent: int
    campaign_daily: int = 20

    @classmethod
    def from_env(cls) -> "PublicConfig":
        enabled = _flag("SIGNALOPS_PUBLIC")
        salt = os.getenv("SIGNALOPS_HASH_SALT", "").strip()
        if enabled and not salt:
            # A random salt would reset every visitor's count on restart.
            raise RuntimeError("SIGNALOPS_HASH_SALT is required when SIGNALOPS_PUBLIC=1.")
        return cls(
            enabled=enabled,
            visitor_daily=_number("SIGNALOPS_VISITOR_DAILY_RUNS", 3),
            site_daily=_number("SIGNALOPS_SITE_DAILY_RUNS", 30),
            trust_proxy=_flag("SIGNALOPS_TRUST_PROXY"),
            salt=salt or secrets.token_hex(16),
            max_concurrent=_number("SIGNALOPS_MAX_CONCURRENT_RUNS", 3 if enabled else 1),
            campaign_daily=_number("SIGNALOPS_VISITOR_DAILY_CAMPAIGNS", 20),
        )


class LimitExceeded(Exception):
    """A visitor or the whole site has used today's live runs."""


def client_ip(request: Request, config: PublicConfig) -> str:
    if config.trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        entries = [item.strip() for item in forwarded.split(",") if item.strip()]
        if entries:
            # The proxy appends the address it saw; anything to the left came from the client and can be forged.
            return entries[-1]
    return request.client.host if request.client else "unknown"


def visitor_hash(request: Request, config: PublicConfig) -> str:
    return hashlib.sha256((config.salt + client_ip(request, config)).encode()).hexdigest()


def today() -> str:
    return datetime.now(UTC).date().isoformat()


def _used(connection: sqlite3.Connection, visitor: str) -> int:
    return Store.usage(connection, today(), visitor)


def remaining(connection: sqlite3.Connection, config: PublicConfig, visitor: str, limit: int | None = None) -> int:
    mine = (config.visitor_daily if limit is None else limit) - _used(connection, visitor)
    site = config.site_daily - _used(connection, SITE)
    return max(0, min(mine, site))


def check(connection: sqlite3.Connection, config: PublicConfig, visitor: str, limit: int | None = None) -> None:
    limit = config.visitor_daily if limit is None else limit
    if _used(connection, visitor) >= limit:
        raise LimitExceeded(
            f"You have used today's {limit} live runs. Try the offline demo, or come back tomorrow."
        )
    if _used(connection, SITE) >= config.site_daily:
        raise LimitExceeded("The public demo has reached today's live-run limit. Try the offline demo, or come back tomorrow.")


def reserve(connection: sqlite3.Connection, config: PublicConfig, visitor: str, limit: int | None = None) -> None:
    """Check and charge in one write transaction, so parallel requests cannot both pass the check."""
    check(connection, config, visitor, limit)
    charge(connection, visitor)


def refund(connection: sqlite3.Connection, visitor: str) -> None:
    """Return a reserved live run after the action failed."""
    for key in (visitor, SITE):
        Store.remove_usage(connection, today(), key)


def reserve_campaign(connection: sqlite3.Connection, config: PublicConfig, visitor: str) -> None:
    """Campaign creation is free but capped, so one visitor cannot fill the database."""
    key = "campaigns:" + visitor
    if _used(connection, key) >= config.campaign_daily:
        raise LimitExceeded(
            f"You have created today's {config.campaign_daily} campaigns. Reuse one, or come back tomorrow."
        )
    Store.add_usage(connection, today(), key)


def charge(connection: sqlite3.Connection, visitor: str) -> None:
    for key in (visitor, SITE):
        Store.add_usage(connection, today(), key)


def visitor_cutoffs(now: datetime | None = None) -> tuple[str, str]:
    """Delete what visitors made before the first, and usage rows of days before the second."""
    moment = now or datetime.now(UTC)
    return (moment - timedelta(hours=24)).isoformat(), (moment - timedelta(days=2)).date().isoformat()


def cleanup(workflow: "Workflow", reseed: Callable[[], Any], now: datetime | None = None) -> int:
    """Delete visitor campaigns older than a day, old usage rows, and restore the sample if it is gone."""
    cutoff, oldest_day = visitor_cutoffs(now)
    with workflow.store.connect(write=True) as connection:
        deleted = workflow.store.delete_visitor_data(connection, cutoff, oldest_day)
        has_sample = workflow.store.has_sample(connection)
    if not has_sample:
        reseed()
    return deleted
