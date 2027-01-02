"""SQLite persistence for a single local worker."""

import hashlib
import json
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid4, uuid5

from . import measure
from .costs import MICROS, Spent
from .models import (
    SENT_CHANNELS,
    SsoConfig, SsoState, Account, AccountSummary, Alert, ApiKey, AuditEvent, Campaign, CampaignInput, Closing, Company, CompanyChange, CompanyDetail, CompanyDetails, CompanyMember,
    Change, CompanyRef, Contact, Contract, CrmSync, Digest, DigestSection, Draft, Feedback, FirstRun, FeedbackInput, Invitation, Member, Outcome, RegisterInput, ResultCounts, ResultRow, Results, Role, Run, Scout, SellerProfile, Verdict, SessionInfo, Step, Suppression, TermsAccepted, User, Watch, Workspace, WritingRules, now,
)

DEFAULT_WORKSPACE = "default"
VISITOR_PREFIX = "visitor-"
RECLAIM = "closing.reclaim"  # Set until the file is rebuilt after a company was deleted.
SERVICE = "service"  # The usage row that counts every live run of a server for companies.
OLDEST_READER = "schema.oldest_reader"  # The oldest schema version whose release can still use this database.
MAX_FEEDBACK = 100  # Entries on one draft.
Actor = tuple[str, str, str]  # Who did something: kind (user, key, operator or local), id, and the name of a key.

# The tables of version 1. A later change to them is a new step in MIGRATIONS, at the end of this file.
SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT NOT NULL, status TEXT NOT NULL, run_limit INTEGER NOT NULL,
    created_by TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS company_usage (
    company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE, month TEXT NOT NULL, count INTEGER NOT NULL,
    PRIMARY KEY(company_id, month)
);
CREATE TABLE IF NOT EXISTS service_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS company_details (
    company_id TEXT PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE, updated_at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS closed_allowances (
    salt TEXT NOT NULL, digest TEXT NOT NULL, month TEXT NOT NULL, remaining INTEGER NOT NULL, PRIMARY KEY(salt, digest)
);
CREATE TABLE IF NOT EXISTS closed_suspensions (salt TEXT NOT NULL, digest TEXT PRIMARY KEY, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS registrations (digest TEXT PRIMARY KEY, payload TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS company_domains (
    domain TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE, approved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS company_sso (
    company_id TEXT PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE, issuer TEXT NOT NULL, client_id TEXT NOT NULL,
    sealed TEXT NOT NULL, version TEXT NOT NULL, role TEXT NOT NULL, required INTEGER NOT NULL, proven INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sso_states (
    digest TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE, payload TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sso_removed (
    company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE, email_digest TEXT NOT NULL, PRIMARY KEY(company_id, email_digest)
);
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, live_limit INTEGER,
    company_id TEXT REFERENCES companies(id), keep_days INTEGER, retention_at TEXT
);
CREATE TABLE IF NOT EXISTS live_usage (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE, month TEXT NOT NULL, count INTEGER NOT NULL,
    PRIMARY KEY(workspace_id, month)
);
CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, mode TEXT NOT NULL, payload TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT 'default'
);
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    domain TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(campaign_id, domain)
);
CREATE TABLE IF NOT EXISTS drafts (
    id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    channel TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(account_id, channel)
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL, charged_on TEXT, place INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS active_run_per_campaign ON runs(campaign_id) WHERE status IN ('running', 'queued');
CREATE TABLE IF NOT EXISTS usage (
    day TEXT NOT NULL, visitor TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(day, visitor)
);
CREATE TABLE IF NOT EXISTS seller_profiles (
    id TEXT PRIMARY KEY, owner TEXT, created_at TEXT NOT NULL, payload TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT 'default'
);
CREATE TABLE IF NOT EXISTS scouts (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS scouts_by_workspace ON scouts(workspace_id);
CREATE TABLE IF NOT EXISTS writing_rules (
    workspace_id TEXT PRIMARY KEY, updated_at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signal_verdicts (
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, signal_id TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(account_id, signal_id)
);
CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, email TEXT NOT NULL,
    payload TEXT NOT NULL, UNIQUE(account_id, email)
);
CREATE TABLE IF NOT EXISTS contact_searches (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS do_not_contact (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE, value TEXT NOT NULL, added_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, value)
);
CREATE TABLE IF NOT EXISTS watches (
    campaign_id TEXT PRIMARY KEY REFERENCES campaigns(id) ON DELETE CASCADE, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0, payload TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS alerts_by_campaign ON alerts(campaign_id, created_at);
CREATE TABLE IF NOT EXISTS crm_syncs (
    draft_id TEXT NOT NULL REFERENCES drafts(id) ON DELETE CASCADE, version INTEGER NOT NULL,
    account_id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(draft_id, version)
);
CREATE TABLE IF NOT EXISTS workspace_integrations (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE, sealed TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memberships (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(workspace_id, user_id)
);
CREATE INDEX IF NOT EXISTS memberships_by_user ON memberships(user_id);
CREATE TABLE IF NOT EXISTS signin_links (digest TEXT PRIMARY KEY, email TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL, seen_at TEXT NOT NULL, agent TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invitations (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE, email TEXT NOT NULL,
    role TEXT NOT NULL, invited_by TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
    UNIQUE(workspace_id, email)
);
CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE, digest TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL, role TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL, used_at TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id) ON DELETE CASCADE, version INTEGER NOT NULL,
    author_id TEXT NOT NULL, body TEXT NOT NULL, change INTEGER NOT NULL, created_at TEXT NOT NULL, resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS feedback_by_draft ON feedback(draft_id);
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    at TEXT NOT NULL, actor_kind TEXT NOT NULL, actor_id TEXT NOT NULL, actor_name TEXT NOT NULL,
    action TEXT NOT NULL, target_id TEXT NOT NULL, summary TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_by_workspace ON audit_events(workspace_id, id);
CREATE TABLE IF NOT EXISTS steps (
    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    scheduled INTEGER NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS steps_by_run ON steps(run_id);
CREATE INDEX IF NOT EXISTS runs_by_campaign ON runs(campaign_id);
CREATE TABLE IF NOT EXISTS first_runs (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL, claimed_at TEXT, PRIMARY KEY(user_id, workspace_id)
);
CREATE TABLE IF NOT EXISTS digests (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, next_at TEXT NOT NULL, covered_to TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS unsubscribe_links (
    digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, created_at TEXT NOT NULL
);
"""


def month() -> str:
    return now()[:7]


def allowance_digest(salt: str, value: str) -> str:
    return hashlib.sha256(f"{salt}:{value.casefold()}".encode()).hexdigest()


def identifier(*parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, "/".join(parts)))


def visitor_workspace(visitor: str) -> str:
    """A public-mode visitor's anonymous workspace. It is derived from the salted hash and has no row."""
    return VISITOR_PREFIX + visitor[:24]


class WorkspaceBusy(Exception):
    """A campaign in the workspace has a queued or running run."""


class MainWorkspace(Exception):
    """A company's first workspace stays. Its owners own the company, and so every workspace of it."""


class OwnsCompany(Exception):
    """An owner of the company cannot be demoted in, or removed from, just one of its workspaces."""


class LastOwner(Exception):
    """A workspace would be left without an owner."""


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """A read transaction: several reads see one consistent state."""
        with self.connect() as connection:
            connection.execute("BEGIN")
            yield connection

    @contextmanager
    def connect(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=8)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            if write:
                started = time.perf_counter()
                try:
                    connection.execute("BEGIN IMMEDIATE")
                finally:  # Also when it gave up: those waits matter most.
                    measure.observe("write_wait", (time.perf_counter() - started) * 1000)
            yield connection

    def backup(self, target: Path) -> None:
        """Copy the live database, including committed changes still in the WAL, and check the copy."""
        with self.connect() as connection, closing(sqlite3.connect(target)) as copy:
            connection.backup(copy)
            self._check(copy)

    @staticmethod
    def _check(connection: sqlite3.Connection) -> None:
        result = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(f"integrity check failed: {result}")

    def row_counts(self) -> dict[str, int]:
        """Check that the database is intact, then count the rows of every table. For trying out a restored copy."""
        with self.connect() as connection:
            self._check(connection)
            tables = [row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name")]
            return {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}

    def state(self, key: str) -> str | None:
        """What the service remembers about itself between restarts, such as when it last copied a backup elsewhere."""
        with self.connect() as connection:
            row = connection.execute("SELECT value FROM service_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_state(self, key: str, value: str) -> None:
        with self.connect(write=True) as connection:
            connection.execute("INSERT INTO service_state VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def initialize(self, keep_queued: bool = False) -> None:
        """Create or upgrade the tables, and mark interrupted runs as failed. A server whose runs queue keeps the queue."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            self._refuse_unreadable(connection)  # Before anything is written.
            connection.execute("PRAGMA journal_mode=WAL")
        for number, migrate in MIGRATIONS:
            with self.connect(write=True) as connection:  # One transaction a step: it is done and numbered, or neither.
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                # Version 1 only adds what is missing. While it is the latest it repeats at every start, as it did before
                # versions had numbers, so a table added to SCHEMA without a step is still created.
                if number > version or number == version == 1:
                    migrate(connection)
                if number > version:
                    connection.execute(f"PRAGMA user_version={number}")
        with self.connect(write=True) as connection:
            self._forget_deleted_people(connection)  # The previous release does not, if it ran in between.
        for run in self.runs():
            if run.status == "running":
                measure.count("cut")
            if run.status == "running" or (run.status == "queued" and not keep_queued):
                with self.connect(write=True) as connection:
                    for step in run.steps:
                        if step.status == "running":
                            step.status = "failed"
                            step.error = "Local server stopped during this stage. Retry to resume."
                            step.finished_at = now()
                            self.write_step(connection, run.id, step)
                    run.status = "failed"
                    run.finished_at = now()
                    self.write_run(connection, run)

    @staticmethod
    def _refuse_unreadable(connection: sqlite3.Connection) -> None:
        """After a rollback the database can be newer than this release. Stop, unless the newer release said we can use it."""
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version <= SCHEMA_VERSION:
            return
        try:
            row = connection.execute("SELECT value FROM service_state WHERE key=?", (OLDEST_READER,)).fetchone()
            if row and int(row[0]) <= SCHEMA_VERSION:
                return
        except (sqlite3.OperationalError, ValueError):
            pass  # No such table, or not a number: nothing says this is safe.
        raise RuntimeError(f"The database has version {version}, and this release only understands version {SCHEMA_VERSION}. "
                           "Nothing was changed. Deploy the newer release again, or restore a copy made before it.")

    @classmethod
    def _create_tables(cls, connection: sqlite3.Connection) -> None:
        """Version 1: every table, and the columns that databases from before numbering may lack. Safe to repeat."""
        connection.execute("DROP INDEX IF EXISTS active_run")  # Old site-wide rule: one run at a time.
        for statement in SCHEMA.split(";"):  # Not executescript, which would commit the transaction first.
            connection.execute(statement)
        for table, column in (
            ("alerts", "delivered INTEGER NOT NULL DEFAULT 0"), ("workspaces", "live_limit INTEGER"),
            ("workspaces", "company_id TEXT REFERENCES companies(id)"), ("workspaces", "keep_days INTEGER"),
            ("workspaces", "retention_at TEXT"), ("runs", "charged_on TEXT"), ("runs", "place INTEGER"),
        ):
            if column.split()[0] not in {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        connection.execute("CREATE INDEX IF NOT EXISTS workspaces_by_company ON workspaces(company_id)")
        cls._migrate_workspaces(connection)
        # The release just before numbering can use this database. Older ones cannot read some rows, and never look here.
        connection.execute("INSERT OR IGNORE INTO service_state VALUES (?, '0')", (OLDEST_READER,))

    @staticmethod
    def _add_service_tables(connection: sqlite3.Connection) -> None:
        """Version 2: what research cost, how the service is doing, and who accepted which terms. New tables only.

        `spending.owner` has no foreign key: closing a company must not lower what the month has cost."""
        connection.execute("CREATE TABLE IF NOT EXISTS spending (day TEXT NOT NULL, owner TEXT NOT NULL, micros INTEGER NOT NULL, "
                           "model_calls INTEGER NOT NULL, searches INTEGER NOT NULL, PRIMARY KEY(day, owner))")
        connection.execute("CREATE TABLE IF NOT EXISTS measures (day TEXT NOT NULL, name TEXT NOT NULL, bucket INTEGER NOT NULL, count INTEGER NOT NULL, "
                           "PRIMARY KEY(day, name, bucket))")
        connection.execute("CREATE TABLE IF NOT EXISTS terms_accepted (company_id TEXT PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE, "
                           "version TEXT NOT NULL, accepted_at TEXT NOT NULL, person_id TEXT NOT NULL)")

    @staticmethod
    def _add_closing_tables(connection: sqlite3.Connection) -> None:
        """Version 3: what companies bought, and which of them are leaving. New tables only."""
        connection.execute("CREATE TABLE IF NOT EXISTS company_contracts (company_id TEXT PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE, "
                           "payload TEXT NOT NULL, reminded INTEGER)")
        connection.execute("CREATE TABLE IF NOT EXISTS closings (company_id TEXT PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE, "
                           "due_at TEXT NOT NULL, by_operator INTEGER NOT NULL)")

    @staticmethod
    def _add_outcomes(connection: sqlite3.Connection) -> None:
        """Version 4: what happened to approved messages. A new table only.

        `draft_id` has no foreign key: the message went out, whatever becomes of its draft. The row goes with its account."""
        connection.execute("CREATE TABLE IF NOT EXISTS outcomes (draft_id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, "
                           "version INTEGER NOT NULL, channel TEXT NOT NULL, signal TEXT NOT NULL, kind TEXT NOT NULL, recorded_at TEXT NOT NULL, actor TEXT)")
        connection.execute("CREATE INDEX IF NOT EXISTS outcomes_by_account ON outcomes(account_id)")

    @staticmethod
    def _add_domain_codes(connection: sqlite3.Connection) -> None:
        """Version 5: the codes with which companies prove their email domains. A new table only."""
        connection.execute("CREATE TABLE IF NOT EXISTS domain_codes (company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE, "
                           "domain TEXT NOT NULL, code TEXT NOT NULL, expires_at TEXT NOT NULL, PRIMARY KEY(company_id, domain))")

    @staticmethod
    def _migrate_workspaces(connection: sqlite3.Connection) -> None:
        """Databases created before workspaces: local rows go to the default workspace, a visitor's to theirs."""
        for table, owner in (("campaigns", "json_extract(payload, '$.owner')"), ("seller_profiles", "owner")):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            if "workspace_id" not in columns:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default'")
                connection.execute(
                    f"UPDATE {table} SET workspace_id=? || substr({owner}, 1, 24) WHERE {owner} IS NOT NULL",
                    (VISITOR_PREFIX,),
                )
                if table == "campaigns":
                    connection.execute("UPDATE campaigns SET payload=json_set(payload, '$.workspace_id', workspace_id)")
            connection.execute(f"CREATE INDEX IF NOT EXISTS {table}_by_workspace ON {table}(workspace_id)")
        connection.execute(
            "INSERT OR IGNORE INTO workspaces(id, name, created_at) VALUES (?, 'My workspace', ?)", (DEFAULT_WORKSPACE, now()),
        )

    # ---- Workspaces ------------------------------------------------------------------------

    def workspaces(self) -> list[Workspace]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT workspaces.id, workspaces.name, workspaces.created_at, COUNT(campaigns.id), live_limit,
                          (SELECT count FROM live_usage WHERE workspace_id=workspaces.id AND month=?),
                          companies.name, companies.website, run_limit,
                          (SELECT id FROM workspaces AS main WHERE main.company_id=workspaces.company_id ORDER BY created_at, rowid LIMIT 1),
                          (SELECT count FROM company_usage WHERE company_usage.company_id=companies.id AND month=?), keep_days,
                          (SELECT due_at FROM closings WHERE closings.company_id=companies.id)
                   FROM workspaces LEFT JOIN companies ON companies.id=workspaces.company_id
                   LEFT JOIN campaigns ON campaigns.workspace_id=workspaces.id
                   GROUP BY workspaces.id ORDER BY workspaces.id != ?, workspaces.created_at, workspaces.name""",
                (month(), month(), DEFAULT_WORKSPACE),
            ).fetchall()
        return [Workspace(id=row[0], name=row[1], created_at=row[2], campaigns=row[3],
                          deletable=row[0] not in (DEFAULT_WORKSPACE, row[9]), live_limit=row[4], live_used=row[5] or 0, keep_days=row[11],
                          company=CompanyRef(name=row[6], website=row[7], run_limit=row[8], runs_used=row[10] or 0, closes_at=row[12]) if row[6] else None) for row in rows]

    def has_workspace(self, workspace_id: str) -> bool:
        with self.connect() as connection:
            return connection.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is not None

    def workspace(self, workspace_id: str) -> Workspace | None:
        return next((item for item in self.workspaces() if item.id == workspace_id), None)

    @staticmethod
    def add_workspace(connection: sqlite3.Connection, workspace_id: str, name: str, time: str, company_id: str | None = None) -> None:
        connection.execute("INSERT INTO workspaces(id, name, created_at, company_id) VALUES (?, ?, ?, ?)",
                           (workspace_id, name, time, company_id))

    def create_workspace(self, name: str, limit: int, owner_id: str | None = None, company_id: str | None = None) -> Workspace | None:
        """A new workspace, or None when there are already `limit` of them (for a person: `limit` they own).
        Counted and inserted atomically."""
        workspace = Workspace(id=str(uuid4()), name=name, created_at=now(), campaigns=0)
        with self.connect(write=True) as connection:
            if company_id:
                counted = connection.execute("SELECT COUNT(*) FROM workspaces WHERE company_id=?", (company_id,)).fetchone()[0]
            else:
                counted = connection.execute(
                    "SELECT COUNT(*) FROM workspaces WHERE ? IS NULL OR id IN "
                    "(SELECT workspace_id FROM memberships WHERE user_id=? AND role='owner')", (owner_id, owner_id)).fetchone()[0]
            if counted >= limit:
                return None
            self.add_workspace(connection, workspace.id, name, workspace.created_at, company_id)
            if owner_id:
                self.add_member(connection, workspace.id, owner_id, "owner", workspace.created_at)
            if company_id:
                self.share_with_owners(connection, company_id)
        return workspace

    def rename_workspace(self, workspace_id: str, name: str) -> bool:
        with self.connect(write=True) as connection:
            return connection.execute("UPDATE workspaces SET name=? WHERE id=?", (name, workspace_id)).rowcount > 0

    def delete_workspace(self, workspace_id: str) -> bool:
        """Delete a workspace with its campaigns (and everything under them) and generated profiles."""
        with self.connect(write=True) as connection:
            company_id = self.company_of(connection, workspace_id)
            if company_id and self.main_workspace(connection, company_id) == workspace_id:
                raise MainWorkspace(workspace_id)
            return self._delete_workspace(connection, workspace_id)

    @classmethod
    def _delete_workspace(cls, connection: sqlite3.Connection, workspace_id: str) -> bool:
        if connection.execute(
            "SELECT 1 FROM runs JOIN campaigns ON campaigns.id=runs.campaign_id "
            "WHERE campaigns.workspace_id=? AND runs.status IN ('queued', 'running')", (workspace_id,),
        ).fetchone():
            raise WorkspaceBusy(workspace_id)
        company_id = cls.company_of(connection, workspace_id)
        if company_id and cls.main_workspace(connection, company_id) == workspace_id:
            # Another workspace's owner now speaks for the company, so its domains have to be proven or approved again.
            connection.execute("DELETE FROM company_domains WHERE company_id=?", (company_id,))
            connection.execute("DELETE FROM domain_codes WHERE company_id=?", (company_id,))
            connection.execute("DELETE FROM company_sso WHERE company_id=?", (company_id,))
            connection.execute("DELETE FROM company_details WHERE company_id=?", (company_id,))
        connection.execute("DELETE FROM campaigns WHERE workspace_id=?", (workspace_id,))
        connection.execute("DELETE FROM seller_profiles WHERE workspace_id=?", (workspace_id,))
        connection.execute("DELETE FROM scouts WHERE workspace_id=?", (workspace_id,))
        connection.execute("DELETE FROM writing_rules WHERE workspace_id=?", (workspace_id,))
        return connection.execute("DELETE FROM workspaces WHERE id=?", (workspace_id,)).rowcount > 0

    # ---- People ----------------------------------------------------------------------------

    @staticmethod
    def purge_expired(connection: sqlite3.Connection, time: str) -> None:
        for table in ("signin_links", "sessions", "invitations", "registrations", "sso_states", "domain_codes"):
            connection.execute(f"DELETE FROM {table} WHERE expires_at <= ?", (time,))
        connection.execute("DELETE FROM usage WHERE visitor LIKE 'signin%' AND day < ?", (time[:10],))

    @staticmethod
    def add_link(connection: sqlite3.Connection, digest: str, email: str, expires_at: str) -> None:
        connection.execute("INSERT INTO signin_links VALUES (?, ?, ?)", (digest, email, expires_at))

    @staticmethod
    def take_link(connection: sqlite3.Connection, digest: str, time: str) -> str | None:
        """The address a sign-in link belongs to. The link is gone afterwards, so it works once."""
        row = connection.execute("SELECT email, expires_at FROM signin_links WHERE digest=?", (digest,)).fetchone()
        connection.execute("DELETE FROM signin_links WHERE digest=?", (digest,))
        return row["email"] if row and row["expires_at"] > time else None

    @staticmethod
    def ensure_user(connection: sqlite3.Connection, email: str, time: str) -> User:
        connection.execute("INSERT OR IGNORE INTO users VALUES (?, ?, '', ?)", (str(uuid4()), email, time))
        return User(**dict(connection.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()))

    @staticmethod
    def name_user(connection: sqlite3.Connection, user_id: str, name: str) -> None:
        connection.execute("UPDATE users SET name=? WHERE id=?", (name, user_id))

    def rename_user(self, user_id: str, name: str) -> None:
        with self.connect(write=True) as connection:
            self.name_user(connection, user_id, name)

    @staticmethod
    def add_session(connection: sqlite3.Connection, digest: str, user_id: str, time: str, expires_at: str, agent: str) -> None:
        connection.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)", (digest, user_id, time, expires_at, time, agent))

    def session_user(self, digest: str, time: str) -> User | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT users.*, sessions.seen_at FROM sessions JOIN users ON users.id=sessions.user_id "
                "WHERE sessions.digest=? AND sessions.expires_at > ?", (digest, time),
            ).fetchone()
        if row is None:
            return None
        if row["seen_at"][:13] != time[:13]:  # Once an hour is enough for "last used".
            with self.connect(write=True) as connection:
                connection.execute("UPDATE sessions SET seen_at=? WHERE digest=?", (time, digest))
        return User(**{key: row[key] for key in User.model_fields})

    def sessions(self, user_id: str, current: str, time: str) -> list[SessionInfo]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM sessions WHERE user_id=? AND expires_at > ? ORDER BY seen_at DESC, created_at DESC", (user_id, time)
            ).fetchall()
        return [SessionInfo(created_at=row["created_at"], seen_at=row["seen_at"], agent=row["agent"],
                            current=row["digest"] == current) for row in rows]

    def end_session(self, digest: str) -> None:
        with self.connect(write=True) as connection:
            connection.execute("DELETE FROM sessions WHERE digest=?", (digest,))

    def end_other_sessions(self, user_id: str, digest: str) -> int:
        with self.connect(write=True) as connection:
            return connection.execute("DELETE FROM sessions WHERE user_id=? AND digest != ?", (user_id, digest)).rowcount

    def delete_user(self, user_id: str) -> None:
        """Delete a person and the workspaces only they belong to. A workspace others use, or the default one, needs
        another owner first. So does a company's main workspace while others use any of the company's workspaces, or
        one of those, such as a client's, would become the main one and its owners would own the company."""
        with self.connect(write=True) as connection:
            owned = connection.execute(
                """SELECT workspaces.id, workspaces.name,
                          (SELECT COUNT(*) FROM memberships WHERE workspace_id=workspaces.id) AS people,
                          (SELECT COUNT(*) FROM memberships WHERE workspace_id=workspaces.id AND role='owner') AS owners
                   FROM memberships JOIN workspaces ON workspaces.id=memberships.workspace_id
                   WHERE memberships.user_id=? AND memberships.role='owner'""", (user_id,),
            ).fetchall()
            stuck = [row["name"] for row in owned if row["owners"] == 1 and (row["people"] > 1 or row["id"] == DEFAULT_WORKSPACE)]
            for row in owned:
                company_id = self.company_of(connection, row["id"])
                if row["owners"] == 1 and row["name"] not in stuck and company_id and self.main_workspace(connection, company_id) == row["id"]:
                    if connection.execute("SELECT 1 FROM memberships JOIN workspaces ON workspaces.id=workspace_id WHERE company_id=? AND user_id != ?",
                                          (company_id, user_id)).fetchone():
                        stuck.append(row["name"])
            if stuck:
                raise LastOwner(", ".join(stuck))
            closing = self._allowances_left(connection, user_id)
            email = connection.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()[0]
            suspended = {row[0] for row in connection.execute("SELECT id FROM companies WHERE status='suspended'")}
            for row in owned:
                if row["people"] == 1:
                    self._delete_workspace(connection, row["id"])
            connection.execute("DELETE FROM companies WHERE id NOT IN (SELECT company_id FROM workspaces WHERE company_id IS NOT NULL)")
            for company_id, values, remaining, registered in closing:
                if connection.execute("SELECT 1 FROM companies WHERE id=?", (company_id,)).fetchone() is None:
                    if company_id in suspended:
                        self._keep_suspension(connection, {value for value in values if "@" in value})
                    self._keep_allowance(connection, values, remaining)
                elif registered:  # The company goes on and keeps its allowance, so this person takes none along.
                    self._keep_allowance(connection, values, 0)
                    if company_id in suspended:
                        self._keep_suspension(connection, {email})
            self._forget_person(connection, user_id, email)
            self._forget_deleted_people(connection)

    @staticmethod
    def _forget_person(connection: sqlite3.Connection, user_id: str, email: str) -> None:
        connection.execute("UPDATE audit_events SET summary=replace(summary, ?, 'a former member') WHERE instr(summary, ?)", (email, email))
        connection.execute("DELETE FROM api_keys WHERE created_by=?", (user_id,))
        connection.execute("DELETE FROM signin_links WHERE email=?", (email,))
        connection.execute("DELETE FROM invitations WHERE email=? OR invited_by=?", (email, user_id))
        connection.execute("DELETE FROM registrations WHERE json_extract(payload, '$.email')=?", (email,))
        connection.execute("DELETE FROM users WHERE id=?", (user_id,))

    # ---- Teams -----------------------------------------------------------------------------

    @staticmethod
    def has_membership(connection: sqlite3.Connection, email: str) -> bool:
        return connection.execute(
            "SELECT 1 FROM memberships JOIN users ON users.id=memberships.user_id WHERE users.email=?", (email,)
        ).fetchone() is not None

    @staticmethod
    def belongs_to_active(connection: sqlite3.Connection, email: str) -> bool:
        row = connection.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
        return bool(row and Store.roles(connection, row[0]))

    @staticmethod
    def roles(connection: sqlite3.Connection, user_id: str) -> dict[str, Role]:
        """The person's role in each of their workspaces, oldest membership first. A suspended company's are left out,
        so every route refuses them."""
        rows = connection.execute(
            "SELECT workspace_id, role FROM memberships JOIN workspaces ON workspaces.id=workspace_id "
            "LEFT JOIN companies ON companies.id=company_id WHERE user_id=? AND COALESCE(status, '') != 'suspended' "
            "ORDER BY memberships.created_at, memberships.rowid", (user_id,))
        return {row[0]: row[1] for row in rows}

    @staticmethod
    def add_member(connection: sqlite3.Connection, workspace_id: str, user_id: str, role: Role, time: str) -> None:
        connection.execute("INSERT OR IGNORE INTO memberships VALUES (?, ?, ?, ?)", (workspace_id, user_id, role, time))
        if role == "owner" and (company_id := Store.company_of(connection, workspace_id)):
            Store.share_with_owners(connection, company_id)

    @staticmethod
    def main_workspace(connection: sqlite3.Connection, company_id: str) -> str | None:
        row = connection.execute("SELECT id FROM workspaces WHERE company_id=? ORDER BY created_at, rowid LIMIT 1", (company_id,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def spaces_of(connection: sqlite3.Connection, company_id: str) -> list[str]:
        """The ids of a company's workspaces, its main one first."""
        return [row[0] for row in connection.execute("SELECT id FROM workspaces WHERE company_id=? ORDER BY created_at, rowid", (company_id,))]

    @staticmethod
    def share_with_owners(connection: sqlite3.Connection, company_id: str) -> None:
        """Make the owners of a company's main workspace owners of all its workspaces, so none is out of their sight."""
        connection.execute(
            """INSERT INTO memberships SELECT workspaces.id, owners.user_id, 'owner', ? FROM workspaces
               JOIN memberships AS owners ON owners.workspace_id=? AND owners.role='owner' WHERE company_id=?
               ON CONFLICT(workspace_id, user_id) DO UPDATE SET role='owner' WHERE role != 'owner'""",
            (now(), Store.main_workspace(connection, company_id), company_id))

    def owns_company(self, workspace_id: str, user_id: str) -> bool:
        """Whether this person owns the company that the workspace belongs to."""
        with self.connect() as connection:
            company_id = self.company_of(connection, workspace_id)
            return company_id is not None and self._role_in(connection, self.main_workspace(connection, company_id), user_id) == "owner"

    @staticmethod
    def _role_in(connection: sqlite3.Connection, workspace_id: str | None, user_id: str) -> str | None:
        row = connection.execute("SELECT role FROM memberships WHERE workspace_id=? AND user_id=?", (workspace_id, user_id)).fetchone()
        return row[0] if row else None

    def members(self, workspace_id: str, connection: sqlite3.Connection | None = None) -> list[Member]:
        query = ("SELECT users.id AS user_id, email, name, role, memberships.created_at AS joined_at FROM memberships "
                 "JOIN users ON users.id=memberships.user_id WHERE workspace_id=? ORDER BY memberships.created_at, memberships.rowid")
        if connection is None:
            with self.connect() as opened:
                rows = opened.execute(query, (workspace_id,)).fetchall()
        else:
            rows = connection.execute(query, (workspace_id,)).fetchall()
        return [Member(**dict(row)) for row in rows]

    def change_member(self, workspace_id: str, user_id: str, role: Role | None, actor: "Actor") -> bool:
        """Set a member's role, or remove them (None). The last owner stays. Keys they made as owner stop working."""
        with self.connect(write=True) as connection:
            row = connection.execute(
                "SELECT role, email FROM memberships JOIN users ON users.id=memberships.user_id WHERE workspace_id=? AND user_id=?",
                (workspace_id, user_id)).fetchone()
            if row is None:
                return False
            if row["role"] == role:
                return True
            places = reach = [workspace_id]
            company_id = self.company_of(connection, workspace_id)
            if company_id and row["role"] == "owner":
                main = self.main_workspace(connection, company_id)
                if main != workspace_id and self._role_in(connection, main, user_id) == "owner":
                    raise OwnsCompany(row["email"])
                if main == workspace_id:  # Their place in the company's other workspaces came from here, so it changes too.
                    places = [item[0] for item in connection.execute(
                        "SELECT id FROM workspaces JOIN memberships ON workspace_id=id WHERE company_id=? AND user_id=? ORDER BY id != ?",
                        (company_id, user_id, workspace_id))]
                    reach = [item[0] for item in connection.execute("SELECT id FROM workspaces WHERE company_id=?", (company_id,))]
            if row["role"] == "owner":
                owners = connection.execute(
                    "SELECT COUNT(*) FROM memberships WHERE workspace_id=? AND role='owner'", (workspace_id,)).fetchone()[0]
                if owners == 1:
                    raise LastOwner(workspace_id)
            if row["role"] == "owner":  # An invitation they sent, or hold, would let them back in.
                connection.executemany("DELETE FROM invitations WHERE workspace_id=? AND (email=? OR invited_by=?)",
                                       [(place, row["email"], user_id) for place in reach])
            for place in places:
                if row["role"] == "owner":
                    connection.execute("DELETE FROM api_keys WHERE workspace_id=? AND created_by=?", (place, user_id))
                if role is None:
                    connection.execute("DELETE FROM memberships WHERE workspace_id=? AND user_id=?", (place, user_id))
                    self.remember_removal(connection, place, row["email"])
                    self.write_event(connection, place, actor, "member.removed", user_id, row["email"])
                else:
                    connection.execute("UPDATE memberships SET role=? WHERE workspace_id=? AND user_id=?", (role, place, user_id))
                    self.write_event(connection, place, actor, "member.changed", user_id, f"{row['email']} from {row['role']} to {role}")
            if company_id and role == "owner":
                self.share_with_owners(connection, company_id)
        return True

    @staticmethod
    def open_invitations(connection: sqlite3.Connection, time: str, workspace_id: str | None = None,
                         email: str | None = None) -> list[Invitation]:
        rows = connection.execute(
            """SELECT invitations.id, workspace_id, workspaces.name AS workspace_name, email, role, invitations.created_at, expires_at
               FROM invitations JOIN workspaces ON workspaces.id=workspace_id
               WHERE expires_at > ? AND (? IS NULL OR workspace_id=?) AND (? IS NULL OR email=?) ORDER BY invitations.created_at""",
            (time, workspace_id, workspace_id, email, email))
        return [Invitation(**dict(row)) for row in rows]

    def save_invitation(self, connection: sqlite3.Connection, workspace_id: str, email: str, role: Role, invited_by: str,
                        time: str, expires_at: str) -> Invitation:
        connection.execute("DELETE FROM invitations WHERE workspace_id=? AND email=?", (workspace_id, email))
        connection.execute("INSERT INTO invitations VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (str(uuid4()), workspace_id, email, role, invited_by, time, expires_at))
        return self.open_invitations(connection, time, workspace_id, email)[0]

    @staticmethod
    def delete_invitation(connection: sqlite3.Connection, workspace_id: str, invitation_id: str) -> str | None:
        """Remove an invitation; returns the address it was for."""
        row = connection.execute("SELECT email FROM invitations WHERE workspace_id=? AND id=?", (workspace_id, invitation_id)).fetchone()
        connection.execute("DELETE FROM invitations WHERE workspace_id=? AND id=?", (workspace_id, invitation_id))
        return row[0] if row else None

    # ---- Companies that register -----------------------------------------------------------

    @staticmethod
    def add_registration(connection: sqlite3.Connection, digest: str, payload: RegisterInput, expires_at: str) -> None:
        """Kept beside the sign-in link with the same hash until the link is used."""
        connection.execute("INSERT INTO registrations VALUES (?, ?, ?)", (digest, payload.model_dump_json(exclude=None if payload.terms else {"terms"}), expires_at))

    @staticmethod
    def take_registration(connection: sqlite3.Connection, digest: str) -> RegisterInput | None:
        row = connection.execute("SELECT payload FROM registrations WHERE digest=?", (digest,)).fetchone()
        connection.execute("DELETE FROM registrations WHERE digest=?", (digest,))
        return RegisterInput.model_validate_json(row[0]) if row else None

    @staticmethod
    def has_company(connection: sqlite3.Connection, user_id: str) -> bool:
        """Whether they registered a company and are still in it."""
        return connection.execute(
            "SELECT 1 FROM companies JOIN workspaces ON company_id=companies.id JOIN memberships ON workspace_id=workspaces.id "
            "WHERE created_by=? AND user_id=?", (user_id, user_id)).fetchone() is not None

    @staticmethod
    def add_company(connection: sqlite3.Connection, company_id: str, payload: RegisterInput, run_limit: int, user_id: str, time: str) -> None:
        connection.execute("INSERT INTO companies VALUES (?, ?, ?, 'active', ?, ?, ?)",
                           (company_id, payload.company, payload.website, run_limit, user_id, time))

    @staticmethod
    def company_details(connection: sqlite3.Connection, company_id: str) -> CompanyDetails | None:
        """None for a company that registered before we asked and has not added them."""
        row = connection.execute("SELECT payload FROM company_details WHERE company_id=?", (company_id,)).fetchone()
        return CompanyDetails.model_validate_json(row[0]) if row else None

    @staticmethod
    def terms(connection: sqlite3.Connection, company_id: str) -> TermsAccepted:
        row = connection.execute("SELECT version, accepted_at FROM terms_accepted WHERE company_id=?", (company_id,)).fetchone()
        return TermsAccepted(terms_version=row[0], terms_accepted_at=row[1]) if row else TermsAccepted()

    @staticmethod
    def write_terms(connection: sqlite3.Connection, company_id: str, version: str, time: str, person_id: str) -> None:
        connection.execute("INSERT INTO terms_accepted VALUES (?, ?, ?, ?)", (company_id, version, time, person_id))

    @staticmethod
    def write_company_details(connection: sqlite3.Connection, company_id: str, details: CompanyDetails) -> None:
        connection.execute("INSERT INTO company_details(company_id, updated_at, payload) VALUES (?, ?, ?) ON CONFLICT(company_id) "
                           "DO UPDATE SET updated_at=excluded.updated_at, payload=excluded.payload", (company_id, now(), details.model_dump_json()))

    @staticmethod
    def _forget_deleted_people(connection: sqlite3.Connection) -> None:
        """Take the name and title of a responsible person out once their account is gone, also where they had already left."""
        connection.execute(
            "UPDATE company_details SET payload=json_set(payload, '$.name', '', '$.job_title', '', '$.person_id', ''), updated_at=? "
            "WHERE json_extract(payload, '$.person_id') NOT IN (SELECT id FROM users UNION SELECT '')", (now(),))

    @staticmethod
    def company_of(connection: sqlite3.Connection, workspace_id: str) -> str | None:
        row = connection.execute("SELECT company_id FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
        return row[0] if row else None

    def workspace_company(self, workspace_id: str) -> str | None:
        with self.connect() as connection:
            return self.company_of(connection, workspace_id)

    def registrant_is_suspended(self, email: str) -> bool:
        with self.connect() as connection:
            return connection.execute("SELECT 1 FROM companies JOIN users ON users.id=created_by WHERE email=? AND status='suspended'",
                                      (email,)).fetchone() is not None

    def is_suspended(self, workspace_id: str) -> bool:
        with self.connect() as connection:
            return connection.execute("SELECT 1 FROM workspaces JOIN companies ON companies.id=company_id "
                                      "WHERE workspaces.id=? AND status='suspended'", (workspace_id,)).fetchone() is not None

    def suspended_companies(self, user_id: str) -> list[str]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT companies.name FROM memberships JOIN workspaces ON workspaces.id=workspace_id "
                "JOIN companies ON companies.id=company_id WHERE user_id=? AND status='suspended' ORDER BY 1", (user_id,)).fetchall()
        return [row[0] for row in rows]

    def companies(self, company_id: str | None = None) -> list[Company]:
        """Every customer, newest first, or one. Counts only: nothing here reads a campaign, account or draft's contents."""
        with self.connect() as connection:
            rows = connection.execute(
                """WITH spaces AS (SELECT id, company_id FROM workspaces WHERE company_id IS NOT NULL)
                   SELECT companies.id, companies.name, website, status, run_limit, companies.created_at,
                     COALESCE(users.email, '') AS registered_by,
                     COALESCE((SELECT count FROM company_usage WHERE company_id=companies.id AND month=?), 0) AS runs_used,
                     COALESCE((SELECT SUM(micros) FROM spending WHERE owner=companies.id AND substr(day, 1, 7)=?), 0) / ? AS month_cost,
                     (SELECT COUNT(DISTINCT user_id) FROM memberships JOIN spaces ON spaces.id=workspace_id WHERE company_id=companies.id) AS people,
                     (SELECT COUNT(*) FROM spaces WHERE company_id=companies.id) AS workspaces,
                     (SELECT COUNT(*) FROM campaigns JOIN spaces ON spaces.id=workspace_id WHERE company_id=companies.id) AS campaigns,
                     (SELECT COUNT(*) FROM accounts JOIN campaigns ON campaigns.id=campaign_id JOIN spaces ON spaces.id=workspace_id
                        WHERE company_id=companies.id) AS accounts,
                     CASE WHEN EXISTS (SELECT 1 FROM runs JOIN campaigns ON campaigns.id=campaign_id JOIN spaces ON spaces.id=workspace_id
                        WHERE company_id=companies.id) THEN 'researching'
                       WHEN EXISTS (SELECT 1 FROM seller_profiles JOIN spaces ON spaces.id=workspace_id WHERE company_id=companies.id)
                        THEN 'product_added' ELSE 'registered' END AS stage,
                     COALESCE(json_extract(company_contracts.payload, '$.plan'), '') AS plan,
                     json_extract(company_contracts.payload, '$.ends_on') AS ends_on,
                     (SELECT due_at FROM closings WHERE company_id=companies.id) AS closes_at,
                     COALESCE((SELECT MAX(at) FROM audit_events JOIN spaces ON spaces.id=workspace_id
                        WHERE company_id=companies.id AND actor_kind != 'operator'), companies.created_at) AS active_at
                   FROM companies LEFT JOIN users ON users.id=created_by LEFT JOIN company_contracts ON company_contracts.company_id=companies.id
                   WHERE ? IS NULL OR companies.id=? ORDER BY companies.created_at DESC, companies.rowid DESC""",
                (month(), month(), float(MICROS), company_id, company_id)).fetchall()
        return [Company(**dict(row)) for row in rows]

    def company_detail(self, company_id: str) -> CompanyDetail | None:
        found = self.companies(company_id)
        if not found:
            return None
        with self.connect() as connection:
            members = connection.execute(
                """SELECT email, users.name, CASE MIN(CASE role WHEN 'owner' THEN 0 WHEN 'member' THEN 1 ELSE 2 END)
                            WHEN 0 THEN 'owner' WHEN 1 THEN 'member' ELSE 'viewer' END AS role,
                          (SELECT MAX(seen_at) FROM sessions WHERE user_id=users.id) AS seen_at
                   FROM memberships JOIN users ON users.id=user_id JOIN workspaces ON workspaces.id=workspace_id
                   WHERE company_id=? GROUP BY users.id ORDER BY MIN(memberships.created_at)""", (company_id,)).fetchall()
            first = connection.execute("SELECT id FROM workspaces WHERE company_id=? ORDER BY created_at, rowid LIMIT 1", (company_id,)).fetchone()
            details, accepted, contract = self.company_details(connection, company_id), self.terms(connection, company_id), self.contract(connection, company_id)
        return CompanyDetail(**found[0].model_dump(), **accepted.model_dump(), details=details, contract=contract, members=[CompanyMember(**dict(row)) for row in members],
                             history=self.events(first[0], 50, area="company") if first else [], **self._sso_facts(company_id))

    def change_company(self, company_id: str, change: CompanyChange, user_id: str) -> bool:
        """An operator's change, written to the audit log of each of the company's workspaces."""
        with self.connect(write=True) as connection:
            row = connection.execute("SELECT name, status, run_limit FROM companies WHERE id=?", (company_id,)).fetchone()
            if row is None:
                return False
            events = []
            if change.status and change.status != row["status"]:
                connection.execute("UPDATE companies SET status=? WHERE id=?", (change.status, company_id))
                if change.status == "suspended":
                    self._stop_runs(connection, company_id)
                events.append(("company.suspended" if change.status == "suspended" else "company.reactivated", row["name"]))
            if change.run_limit is not None and change.run_limit != row["run_limit"]:
                connection.execute("UPDATE companies SET run_limit=? WHERE id=?", (change.run_limit, company_id))
                events.append(("company.limit_changed", f"From {row['run_limit']} to {change.run_limit} live runs a month"))
            for workspace in connection.execute("SELECT id FROM workspaces WHERE company_id=?", (company_id,)).fetchall():
                for action, summary in events:
                    self.write_event(connection, workspace[0], ("operator", user_id, ""), action, company_id, summary)
        return True

    # ---- Contracts and closing a company ---------------------------------------------------

    @staticmethod
    def contract(connection: sqlite3.Connection, company_id: str) -> Contract | None:
        row = connection.execute("SELECT payload FROM company_contracts WHERE company_id=?", (company_id,)).fetchone()
        return Contract.model_validate_json(row[0]) if row else None

    def write_contract(self, company_id: str, contract: Contract, reminded: int | None, summary: str, user_id: str) -> bool:
        """Save what a company bought. `reminded` is the step that is already behind us; it is kept while the last day stays."""
        with self.connect(write=True) as connection:
            if connection.execute("SELECT 1 FROM companies WHERE id=?", (company_id,)).fetchone() is None:
                return False
            before = self.contract(connection, company_id)
            if before == contract:
                return True
            connection.execute(
                "INSERT INTO company_contracts VALUES (?, ?, ?) ON CONFLICT(company_id) DO UPDATE SET payload=excluded.payload, reminded=excluded.reminded "
                "WHERE json_extract(payload, '$.ends_on') != json_extract(excluded.payload, '$.ends_on')",
                (company_id, contract.model_dump_json(), reminded))
            connection.execute("UPDATE company_contracts SET payload=? WHERE company_id=?", (contract.model_dump_json(), company_id))
            self._write_company_event(connection, company_id, ("operator", user_id, ""), "company.contract_changed", summary)
        return True

    def running_contracts(self) -> list[tuple[str, str, Contract, int | None]]:
        """Every contract with its company's id and name and the last reminder sent. Not those of companies that are closing."""
        with self.connect() as connection:
            rows = connection.execute("SELECT company_id, name, payload, reminded FROM company_contracts JOIN companies ON companies.id=company_id "
                                      "WHERE company_id NOT IN (SELECT company_id FROM closings)").fetchall()
        return [(row[0], row[1], Contract.model_validate_json(row[2]), row[3]) for row in rows]

    def note_reminder(self, company_id: str, step: int) -> None:
        with self.connect(write=True) as connection:
            connection.execute("UPDATE company_contracts SET reminded=? WHERE company_id=?", (step, company_id))

    @classmethod
    def _write_company_event(cls, connection: sqlite3.Connection, company_id: str, actor: Actor, action: str, summary: str) -> None:
        for workspace in connection.execute("SELECT id FROM workspaces WHERE company_id=?", (company_id,)).fetchall():
            cls.write_event(connection, workspace[0], actor, action, company_id, summary)

    @staticmethod
    def closing(connection: sqlite3.Connection, company_id: str) -> Closing | None:
        row = connection.execute("SELECT due_at, by_operator FROM closings WHERE company_id=?", (company_id,)).fetchone()
        return Closing(closes_at=row[0], by_operator=bool(row[1])) if row else None

    def schedule_closing(self, company_id: str, due_at: str, actor: Actor) -> bool:
        """False when it is closing already: asking again must not move the date."""
        by_operator = actor[0] == "operator"
        with self.connect(write=True) as connection:
            if connection.execute("INSERT OR IGNORE INTO closings VALUES (?, ?, ?)", (company_id, due_at, by_operator)).rowcount == 0:
                return False
            self._write_company_event(connection, company_id, actor, "company.closing_scheduled" if by_operator else "workspace.closing_scheduled", f"For {due_at[:10]}")
        return True

    def keep_company(self, company_id: str, actor: Actor) -> bool:
        by_operator = actor[0] == "operator"
        with self.connect(write=True) as connection:
            if connection.execute("DELETE FROM closings WHERE company_id=? AND by_operator <= ?", (company_id, by_operator)).rowcount == 0:
                return False
            self._write_company_event(connection, company_id, actor, "company.closing_cancelled" if by_operator else "workspace.closing_cancelled", "")
        return True

    def due_closings(self, time: str) -> list[str]:
        with self.connect() as connection:
            return [row[0] for row in connection.execute("SELECT company_id FROM closings WHERE due_at <= ? ORDER BY due_at", (time,))]

    def company_owners(self, company_id: str) -> tuple[str, list[str]]:
        """A company's name, and the addresses of those who own it."""
        with self.connect() as connection:
            name = connection.execute("SELECT name FROM companies WHERE id=?", (company_id,)).fetchone()
            rows = connection.execute("SELECT email FROM memberships JOIN users ON users.id=user_id WHERE workspace_id=? AND role='owner' ORDER BY email",
                                      (self.main_workspace(connection, company_id),)).fetchall()
        return (name[0] if name else ""), [row[0] for row in rows]

    def stop_company_runs(self, company_id: str) -> None:
        with self.connect(write=True) as connection:
            self._stop_runs(connection, company_id)

    def close_company(self, company_id: str, time: str, keep_email: str) -> bool:
        """Delete a company whose time has come, with everything in it and everyone who is in no other workspace. False
        when someone kept it meanwhile. `keep_email` is the operator's, whose account stays. Raises WorkspaceBusy while a
        run is going. `reclaim` must follow, or deleted text stays readable in the file's free space."""
        with self.connect(write=True) as connection:
            if connection.execute("SELECT 1 FROM closings WHERE company_id=? AND due_at <= ?", (company_id, time)).fetchone() is None:
                return False
            company = connection.execute(
                "SELECT website, status, run_limit, email, COALESCE((SELECT count FROM company_usage WHERE company_id=companies.id AND month=?), 0) AS used "
                "FROM companies LEFT JOIN users ON users.id=created_by WHERE companies.id=?", (month(), company_id)).fetchone()
            main = self.main_workspace(connection, company_id)
            owners = {row[0] for row in connection.execute("SELECT email FROM memberships JOIN users ON users.id=user_id WHERE workspace_id=? AND role='owner'", (main,))}
            spaces = self.spaces_of(connection, company_id)
            leaving = connection.execute(
                "SELECT id, email FROM users WHERE email != ? AND id IN (SELECT user_id FROM memberships JOIN workspaces ON workspaces.id=workspace_id WHERE company_id=?) "
                "AND id NOT IN (SELECT user_id FROM memberships JOIN workspaces ON workspaces.id=workspace_id WHERE company_id IS NOT ?)",
                (keep_email, company_id, company_id)).fetchall()
            emails = (owners | {company["email"]}) - {None, keep_email}
            suspended = company["status"] == "suspended"
            if suspended:
                self._keep_suspension(connection, emails)
            self._keep_allowance(connection, emails | {host for host in [urlsplit(company["website"]).hostname] if host},
                                 0 if suspended else max(company["run_limit"] - company["used"], 0))
            connection.execute(  # Links of people who were invited and never came.
                "DELETE FROM signin_links WHERE email IN (SELECT email FROM invitations JOIN workspaces ON workspaces.id=workspace_id WHERE company_id=?) "
                "AND email NOT IN (SELECT email FROM users)", (company_id,))
            for workspace_id in reversed(spaces):
                self._delete_workspace(connection, workspace_id)
            for owner in (company_id, *spaces):
                connection.execute("DELETE FROM usage WHERE instr(visitor, ?)", (owner,))
            connection.execute("DELETE FROM companies WHERE id=?", (company_id,))
            for user_id, email in leaving:
                self._forget_person(connection, user_id, email)
            self._forget_deleted_people(connection)
            connection.execute("INSERT OR REPLACE INTO service_state VALUES (?, '1')", (RECLAIM,))
        return True

    def reclaim(self) -> None:
        """Rebuild the file after a company was deleted. It is remembered in the database, so a failure is tried again."""
        if self.state(RECLAIM) != "1":
            return
        with closing(sqlite3.connect(self.path, timeout=8, isolation_level=None)) as connection:
            connection.execute("VACUUM")
            if connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                return  # Someone is reading, so the old pages are still in the log.
        self.set_state(RECLAIM, "0")

    @staticmethod
    def _stop_runs(connection: sqlite3.Connection, company_id: str) -> None:
        """Cancel a company's queued runs and return what they were charged. Its running ones stop before their next stage."""
        rows = connection.execute(
            "SELECT runs.id FROM runs JOIN campaigns ON campaigns.id=campaign_id "
            "JOIN workspaces ON workspaces.id=workspace_id WHERE company_id=? AND runs.status IN ('queued', 'running')", (company_id,)).fetchall()
        for row in rows:
            run = Store.read_run(connection, row["id"])
            assert run
            run.cancellation_requested = True
            if run.status == "queued":
                Store.cancel_queued(connection, run)
            Store.write_run(connection, run)

    @staticmethod
    def cancel_queued(connection: sqlite3.Connection, run: Run) -> None:
        """End a run that never started, and return its live run. The caller writes the run."""
        run.status, run.finished_at = "cancelled", now()
        row = connection.execute("SELECT workspace_id, charged_on FROM runs JOIN campaigns ON campaigns.id=campaign_id WHERE runs.id=?",
                                 (run.id,)).fetchone()
        if row and row["charged_on"]:
            Store.return_live_run(connection, row["workspace_id"], row["charged_on"])
            connection.execute("UPDATE runs SET charged_on=NULL WHERE id=?", (run.id,))

    # What a closed company had left this month, so that registering again does not start a fresh allowance. Entries hold
    # salted hashes, and those of one company share a salt.

    @staticmethod
    def _allowances_left(connection: sqlite3.Connection, user_id: str) -> list[tuple[str, set[str], int, bool]]:
        """For each company this person registered or belongs to: its id, the domain and addresses that stand for it, the
        live runs it has left this month, and whether they registered it."""
        rows = connection.execute(
            """SELECT companies.id, website, users.email AS registrant, created_by=? AS registered,
                      (SELECT email FROM users WHERE id=?) AS email,
                      CASE status WHEN 'suspended' THEN 0 ELSE MAX(run_limit - COALESCE(
                          (SELECT count FROM company_usage WHERE company_id=companies.id AND month=?), 0), 0) END AS remaining
               FROM companies LEFT JOIN users ON users.id=created_by
               WHERE created_by=? OR companies.id IN (SELECT company_id FROM workspaces JOIN memberships ON workspace_id=workspaces.id
                                                      WHERE user_id=?)""", (user_id, user_id, month(), user_id, user_id)).fetchall()
        return [(row["id"], {value for value in (urlsplit(row["website"]).hostname, row["email"], row["registrant"]) if value},
                 row["remaining"], bool(row["registered"])) for row in rows]

    @staticmethod
    def _closed_allowances(connection: sqlite3.Connection, values: set[str]) -> list[sqlite3.Row]:
        """This month's entries for any of these domains and addresses."""
        rows = connection.execute("SELECT * FROM closed_allowances WHERE month=?", (month(),)).fetchall()
        return [row for row in rows if any(allowance_digest(row["salt"], value) == row["digest"] for value in values)]

    @staticmethod
    def _keep_allowance(connection: sqlite3.Connection, values: set[str], remaining: int) -> None:
        for row in Store._closed_allowances(connection, values):  # From an earlier company of theirs: used up when they registered again.
            connection.execute("DELETE FROM closed_allowances WHERE salt=? AND digest=?", (row["salt"], row["digest"]))
        salt = secrets.token_hex(16)
        connection.executemany("INSERT INTO closed_allowances VALUES (?, ?, ?, ?)",
                               [(salt, allowance_digest(salt, value), month(), remaining) for value in sorted(values)])

    @staticmethod
    def _keep_suspension(connection: sqlite3.Connection, emails: set[str]) -> None:
        """Remember for a year that a suspended company closed with these addresses. Not its website: a stranger could
        have typed someone else's."""
        expires_at = (datetime.fromisoformat(now()) + timedelta(days=365)).isoformat()
        for email in sorted(emails):
            salt = secrets.token_hex(16)
            connection.execute("INSERT INTO closed_suspensions VALUES (?, ?, ?)", (salt, allowance_digest(salt, email), expires_at))

    @staticmethod
    def carry_suspension(connection: sqlite3.Connection, company_id: str, email: str) -> bool:
        """Start a new company suspended when this address closed a suspended one. The operator can reactivate it."""
        rows = connection.execute("SELECT salt, digest FROM closed_suspensions WHERE expires_at > ?", (now(),)).fetchall()
        mine = [row["digest"] for row in rows if allowance_digest(row["salt"], email) == row["digest"]]
        if mine:
            connection.execute("UPDATE companies SET status='suspended' WHERE id=?", (company_id,))
            connection.executemany("DELETE FROM closed_suspensions WHERE digest=?", [(item,) for item in mine])
        return bool(mine)

    @staticmethod
    def carry_allowance(connection: sqlite3.Connection, company_id: str, website: str, email: str, run_limit: int) -> None:
        """Start a new company with no more live runs than a closed one with this domain or address had left. They move:
        nobody else can claim them."""
        found = Store._closed_allowances(connection, {urlsplit(website).hostname or website, email})
        if not found:
            return
        used = max(run_limit - min(row["remaining"] for row in found), 0)
        connection.execute("INSERT INTO company_usage VALUES (?, ?, ?)", (company_id, month(), used))
        connection.executemany("UPDATE closed_allowances SET remaining=0 WHERE salt=?", [(row["salt"],) for row in found])

    def forget_allowances(self) -> None:
        """Delete the entries of past months, and suspensions older than a year."""
        with self.connect() as connection:
            if connection.execute("SELECT 1 FROM closed_allowances WHERE month < ? UNION SELECT 1 FROM closed_suspensions WHERE expires_at < ?",
                                  (month(), now())).fetchone() is None:
                return
        with self.connect(write=True) as connection:
            connection.execute("DELETE FROM closed_suspensions WHERE expires_at < ?", (now(),))
            connection.execute("DELETE FROM closed_allowances WHERE month < ?", (month(),))

    # ---- Feedback on drafts ------------------------------------------------------------------

    @staticmethod
    def add_feedback(connection: sqlite3.Connection, draft: Draft, author_id: str, payload: FeedbackInput) -> str | None:
        """The new entry's id, or None when the draft has as many as it may."""
        if connection.execute("SELECT COUNT(*) FROM feedback WHERE draft_id=?", (draft.id,)).fetchone()[0] >= MAX_FEEDBACK:
            return None
        feedback_id = str(uuid4())
        connection.execute("INSERT INTO feedback VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                           (feedback_id, draft.id, draft.version, author_id, payload.body, payload.change, now()))
        return feedback_id

    @staticmethod
    def open_change_requests(connection: sqlite3.Connection, draft_id: str) -> int:
        return connection.execute(
            "SELECT COUNT(*) FROM feedback WHERE draft_id=? AND change=1 AND resolved_at IS NULL", (draft_id,)).fetchone()[0]

    @staticmethod
    def resolve_feedback(connection: sqlite3.Connection, feedback_id: str) -> None:
        connection.execute("UPDATE feedback SET resolved_at=? WHERE id=? AND resolved_at IS NULL", (now(), feedback_id))

    def feedback(self, workspace_id: str, feedback_id: str | None = None) -> list[Feedback]:
        """A workspace's feedback, oldest first, or one entry of it. Names are looked up now, like the audit log's."""
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT feedback.id, draft_id, version, body, change, feedback.created_at, resolved_at,
                          COALESCE(NULLIF(users.name, ''), users.email, 'Former member') AS author
                   FROM feedback JOIN drafts ON drafts.id=draft_id JOIN accounts ON accounts.id=drafts.account_id
                   JOIN campaigns ON campaigns.id=accounts.campaign_id LEFT JOIN users ON users.id=author_id
                   WHERE campaigns.workspace_id=? AND (? IS NULL OR feedback.id=?) ORDER BY feedback.created_at, feedback.rowid""",
                (workspace_id, feedback_id, feedback_id)).fetchall()
        return [Feedback(**dict(row)) for row in rows]

    # ---- Email updates ---------------------------------------------------------------------

    def note_first_run(self, user_id: str, workspace_id: str, run_id: str) -> None:
        """Remember the first run a person started in a workspace. Call it before the run is in the audit log. A run
        that was cancelled or deleted before its email went out gives its place to this one."""
        with self.connect(write=True) as connection:
            row = connection.execute("SELECT run_id, claimed_at FROM first_runs WHERE user_id=? AND workspace_id=?", (user_id, workspace_id)).fetchone()
            if row:
                earlier = self.read_run(connection, row["run_id"])
                if row["claimed_at"] is None and (earlier is None or earlier.status == "cancelled"):
                    connection.execute("UPDATE first_runs SET run_id=? WHERE user_id=? AND workspace_id=?", (run_id, user_id, workspace_id))
            elif connection.execute("SELECT 1 FROM audit_events WHERE workspace_id=? AND actor_kind='user' AND actor_id=? AND action='campaign.run'",
                                    (workspace_id, user_id)).fetchone() is None:  # Else they started before first runs were noted.
                connection.execute("INSERT INTO first_runs VALUES (?, ?, ?, NULL)", (user_id, workspace_id, run_id))

    def finished_first_runs(self) -> list[tuple[str, str]]:
        with self.connect() as connection:
            rows = connection.execute("SELECT user_id, workspace_id FROM first_runs JOIN runs ON runs.id=run_id "
                                      "WHERE claimed_at IS NULL AND status IN ('completed', 'partial', 'failed') ORDER BY first_runs.rowid").fetchall()
        return [(row[0], row[1]) for row in rows]

    def take_first_run(self, user_id: str, workspace_id: str, time: str) -> FirstRun | None:
        """Claim the email about a finished first run, once. None when it is taken, or the person may no longer see
        the workspace: then nobody is told."""
        with self.connect(write=True) as connection:
            row = connection.execute("SELECT run_id, email FROM first_runs JOIN users ON users.id=user_id "
                                     "WHERE user_id=? AND workspace_id=? AND claimed_at IS NULL", (user_id, workspace_id)).fetchone()
            run = self.read_run(connection, row["run_id"]) if row else None
            if run is None or run.status not in ("completed", "partial", "failed"):
                return None
            connection.execute("UPDATE first_runs SET claimed_at=? WHERE user_id=? AND workspace_id=?", (time, user_id, workspace_id))
            campaign = self.read_campaign(connection, run.campaign_id)
            if campaign is None or campaign.workspace_id != workspace_id or workspace_id not in self.roles(connection, user_id):
                return None
            found = [account for item in self.account_ids(connection, campaign.id) if (account := self.read_account(connection, item))]
        passed = {account.id: sum(draft.status == "pending" and draft.review.status == "pass" for draft in account.drafts) for account in found}
        return FirstRun(
            email=row["email"], workspace_id=workspace_id, campaign=campaign.name, status=run.status,
            researched=sum(account.research_status == "researched" for account in found), ready=sum(passed.values()),
            held=sum(bool(account.drafts) and not account.strongest_signal
                     and all(draft.review.status != "pass" for draft in account.drafts) for account in found))

    def digest_at(self, user_id: str) -> str | None:
        """When the person's next weekly digest is due. None when it is off."""
        with self.connect() as connection:
            row = connection.execute("SELECT next_at FROM digests WHERE user_id=?", (user_id,)).fetchone()
        return row[0] if row else None

    def set_digest(self, user_id: str, weekly: bool, time: str, next_at: str) -> None:
        with self.connect(write=True) as connection:
            if weekly:
                connection.execute("INSERT OR IGNORE INTO digests VALUES (?, ?, ?)", (user_id, next_at, time))
            else:
                connection.execute("DELETE FROM digests WHERE user_id=?", (user_id,))

    def due_digests(self, time: str) -> list[str]:
        with self.connect() as connection:
            return [row[0] for row in connection.execute("SELECT user_id FROM digests WHERE next_at <= ? ORDER BY next_at, rowid", (time,))]

    def take_digest(self, user_id: str, time: str, until: str, next_at: str, link: str, links_before: str) -> Digest | None:
        """Claim a person's weekly digest: move it to `next_at` and return what changed up to `until`, or None when it is
        not due or nothing changed. `link` is the hash of its unsubscribe token. One transaction, so what they may see
        is decided at the moment the email is claimed."""
        with self.connect(write=True) as connection:
            row = connection.execute("SELECT email, covered_to FROM digests JOIN users ON users.id=user_id WHERE user_id=? AND next_at <= ?",
                                     (user_id, time)).fetchone()
            if row is None:
                return None
            since, until = row["covered_to"], max(row["covered_to"], until)
            connection.execute("UPDATE digests SET next_at=?, covered_to=? WHERE user_id=?", (next_at, until, user_id))
            connection.execute("DELETE FROM unsubscribe_links WHERE created_at < ?", (links_before,))
            roles = self.roles(connection, user_id)
            sections = [section for item in roles if (section := self._digest_section(connection, item, since, until, time[:7])).changes]
            if not sections:
                return None
            connection.execute("INSERT INTO unsubscribe_links VALUES (?, ?, ?)", (link, user_id, time))
        return Digest(email=row["email"], since=since, until=until, sections=sections, quiet=len(roles) - len(sections))

    @staticmethod
    def _digest_section(connection: sqlite3.Connection, workspace_id: str, since: str, until: str, in_month: str) -> DigestSection:
        rows = connection.execute(
            """SELECT json_extract(alerts.payload, '$.account_name') AS account, json_extract(alerts.payload, '$.category') AS category,
                      json_extract(alerts.payload, '$.kind') AS kind, mode='demo' AS simulated
               FROM alerts JOIN campaigns ON campaigns.id=campaign_id
               WHERE workspace_id=? AND alerts.created_at > ? AND alerts.created_at <= ? ORDER BY alerts.created_at, alerts.rowid""",
            (workspace_id, since, until)).fetchall()
        waiting = connection.execute(
            "SELECT COUNT(*) FROM drafts JOIN accounts ON accounts.id=account_id JOIN campaigns ON campaigns.id=campaign_id "
            "WHERE workspace_id=? AND json_extract(drafts.payload, '$.status')='pending'", (workspace_id,)).fetchone()[0]
        about = connection.execute(
            """SELECT workspaces.name, live_limit, run_limit, companies.id,
                      (SELECT count FROM live_usage WHERE workspace_id=workspaces.id AND month=?),
                      (SELECT count FROM company_usage WHERE company_usage.company_id=companies.id AND month=?)
               FROM workspaces LEFT JOIN companies ON companies.id=workspaces.company_id WHERE workspaces.id=?""",
            (in_month, in_month, workspace_id)).fetchone()
        return DigestSection(workspace_id=workspace_id, name=about[0], changes=[Change(**dict(row)) for row in rows], waiting=waiting,
                             live_limit=about[1], live_used=about[4] or 0, company_limit=about[2], company_used=(about[5] or 0) if about[3] else None)

    def reopen_digest(self, user_id: str, since: str, until: str) -> None:
        """The mail server refused a digest: let the next one cover the same time."""
        with self.connect(write=True) as connection:
            connection.execute("UPDATE digests SET covered_to=? WHERE user_id=? AND covered_to=?", (since, user_id, until))

    def unsubscribe(self, link: str) -> bool:
        """Turn off the weekly digest of the person this link was sent to. False when nobody has such a link."""
        with self.connect(write=True) as connection:
            row = connection.execute("SELECT user_id FROM unsubscribe_links WHERE digest=?", (link,)).fetchone()
            if row is None:
                return False
            connection.execute("DELETE FROM digests WHERE user_id=?", (row[0],))
        return True

    # ---- Data retention --------------------------------------------------------------------

    @staticmethod
    def _last_used(connection: sqlite3.Connection, workspace_id: str, before: str, campaign_id: str | None = None) -> list[tuple[str, str]]:
        """(id, name) of a workspace's campaigns with no activity since `before`, longest unused first. Watched campaigns
        and the sample are never among them. docs/superpowers/specs/2026-12-25-email-updates-retention-design.md says
        what counts as activity."""
        rows = connection.execute(
            """SELECT id, name FROM (
                 SELECT campaigns.id, json_extract(campaigns.payload, '$.name') AS name, MAX(
                   campaigns.created_at,
                   COALESCE((SELECT MAX(MAX(started_at, COALESCE(json_extract(payload, '$.finished_at'), ''))) FROM runs WHERE campaign_id=campaigns.id), ''),
                   COALESCE((SELECT MAX(json_extract(payload, '$.updated_at')) FROM accounts WHERE campaign_id=campaigns.id), ''),
                   COALESCE((SELECT MAX(json_extract(drafts.payload, '$.updated_at')) FROM drafts JOIN accounts ON accounts.id=account_id
                             WHERE campaign_id=campaigns.id), ''),
                   COALESCE((SELECT MAX(MAX(feedback.created_at, COALESCE(resolved_at, ''))) FROM feedback JOIN drafts ON drafts.id=draft_id
                             JOIN accounts ON accounts.id=drafts.account_id WHERE campaign_id=campaigns.id), ''),
                   COALESCE((SELECT MAX(json_extract(crm_syncs.payload, '$.synced_at')) FROM crm_syncs JOIN drafts ON drafts.id=draft_id
                             JOIN accounts ON accounts.id=drafts.account_id WHERE campaign_id=campaigns.id), ''),
                   COALESCE((SELECT MAX(recorded_at) FROM outcomes JOIN accounts ON accounts.id=account_id WHERE campaign_id=campaigns.id), ''),
                   COALESCE((SELECT MAX(at) FROM audit_events WHERE audit_events.workspace_id=campaigns.workspace_id
                             AND ((action LIKE 'campaign.%' AND target_id=campaigns.id) OR action='company.reactivated'
                               OR (action='draft.outcome_cleared' AND target_id IN (SELECT drafts.id FROM drafts JOIN accounts ON accounts.id=drafts.account_id
                                                                                    WHERE campaign_id=campaigns.id)))), '')) AS used_at
                 FROM campaigns WHERE workspace_id=? AND (? IS NULL OR campaigns.id=?) AND json_extract(campaigns.payload, '$.is_sample')=0
                   AND campaigns.id NOT IN (SELECT campaign_id FROM watches))
               WHERE used_at < ? ORDER BY used_at, id""", (workspace_id, campaign_id, campaign_id, before)).fetchall()
        return [(row[0], row[1]) for row in rows]

    @staticmethod
    def _contents(connection: sqlite3.Connection, campaign_id: str) -> tuple[int, int, int]:
        """How many accounts, drafts and runs a campaign holds."""
        row = connection.execute(
            "SELECT (SELECT COUNT(*) FROM accounts WHERE campaign_id=?), (SELECT COUNT(*) FROM drafts JOIN accounts ON accounts.id=account_id "
            "WHERE campaign_id=?), (SELECT COUNT(*) FROM runs WHERE campaign_id=?)", (campaign_id, campaign_id, campaign_id)).fetchone()
        return row[0], row[1], row[2]

    def unused_campaigns(self, workspace_id: str, before: str) -> list[tuple[str, str, int, int]]:
        """Id, name, accounts and drafts of each campaign that a retention pass with this cutoff would delete."""
        with self.snapshot() as connection:
            return [(key, name, *self._contents(connection, key)[:2]) for key, name in self._last_used(connection, workspace_id, before)]

    def set_retention(self, workspace_id: str, keep_days: int | None, first_check: str, actor: "Actor") -> None:
        """Saving the same choice again changes nothing, so it does not put off the next pass."""
        with self.connect(write=True) as connection:
            if connection.execute("UPDATE workspaces SET keep_days=?, retention_at=? WHERE id=? AND keep_days IS NOT ?",
                                  (keep_days, first_check if keep_days else None, workspace_id, keep_days)).rowcount:
                self.write_event(connection, workspace_id, actor, "workspace.retention_changed", workspace_id,
                                 f"Deleted after {keep_days} days without activity" if keep_days else "Kept forever")

    def _retention_due(self, connection: sqlite3.Connection, workspace_id: str, time: str) -> int | None:
        """The days to keep, when a pass may delete from this workspace right now."""
        row = connection.execute(
            "SELECT keep_days FROM workspaces LEFT JOIN companies ON companies.id=company_id WHERE workspaces.id=? AND keep_days IS NOT NULL "
            "AND retention_at <= ? AND COALESCE(status, '') != 'suspended' AND NOT EXISTS (SELECT 1 FROM runs JOIN campaigns "
            "ON campaigns.id=campaign_id WHERE workspace_id=workspaces.id AND runs.status IN ('queued', 'running'))", (workspace_id, time)).fetchone()
        return row[0] if row else None

    def due_retention(self, time: str) -> list[tuple[str, int]]:
        """Workspaces whose daily pass may start now, with the days each keeps."""
        with self.connect() as connection:
            rows = connection.execute("SELECT id FROM workspaces WHERE keep_days IS NOT NULL AND retention_at <= ? ORDER BY retention_at", (time,)).fetchall()
            return [(row[0], days) for row in rows if (days := self._retention_due(connection, row[0], time))]

    def expire_campaign(self, workspace_id: str, campaign_id: str, time: datetime) -> bool:
        """Delete one unused campaign with everything under it, and record it, in one short transaction. Checks everything
        again first: the setting, the campaign's last use and the workspace's runs may have changed since the pass began."""
        with self.connect(write=True) as connection:
            days = self._retention_due(connection, workspace_id, time.isoformat())
            if not days or not (found := self._last_used(connection, workspace_id, (time - timedelta(days=days)).isoformat(), campaign_id)):
                return False
            counts = zip(self._contents(connection, campaign_id), ("account", "draft", "run"), strict=True)
            accounts, drafts, runs = (f"{number} {noun}{'' if number == 1 else 's'}" for number, noun in counts)
            connection.execute("DELETE FROM campaigns WHERE id=?", (campaign_id,))
            self.write_event(connection, workspace_id, ("operator", "", ""), "campaign.expired", campaign_id,
                             f"{found[0][1]}, with {accounts}, {drafts} and {runs}, after {days} days without activity")
        return True

    def finish_retention(self, workspace_id: str, time: str, next_at: str) -> None:
        """The pass is done for today, unless a run or a new setting interrupted it."""
        with self.connect(write=True) as connection:
            if self._retention_due(connection, workspace_id, time):
                connection.execute("UPDATE workspaces SET retention_at=? WHERE id=?", (next_at, workspace_id))

    # ---- API keys --------------------------------------------------------------------------

    @staticmethod
    def add_key(connection: sqlite3.Connection, workspace_id: str, key: ApiKey, digest: str, created_by: str) -> None:
        connection.execute("INSERT INTO api_keys VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                           (key.id, workspace_id, digest, key.name, key.role, created_by, key.created_at))

    def keys(self, workspace_id: str) -> list[ApiKey]:
        with self.connect() as connection:
            rows = connection.execute("SELECT id, name, role, created_at, used_at FROM api_keys WHERE workspace_id=? "
                                      "ORDER BY created_at DESC, rowid DESC", (workspace_id,)).fetchall()
        return [ApiKey(**dict(row)) for row in rows]

    def key_holder(self, digest: str, time: str) -> tuple[ApiKey, str] | None:
        """The key with this hash and its workspace."""
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM api_keys WHERE digest=?", (digest,)).fetchone()
        if row is None:
            return None
        if (row["used_at"] or "")[:13] != time[:13]:
            with self.connect(write=True) as connection:
                connection.execute("UPDATE api_keys SET used_at=? WHERE id=?", (time, row["id"]))
        return ApiKey(**{key: row[key] for key in ApiKey.model_fields}), row["workspace_id"]

    def delete_key(self, workspace_id: str, key_id: str, actor: "Actor") -> bool:
        with self.connect(write=True) as connection:
            row = connection.execute("SELECT name FROM api_keys WHERE workspace_id=? AND id=?", (workspace_id, key_id)).fetchone()
            if row is None:
                return False
            connection.execute("DELETE FROM api_keys WHERE id=?", (key_id,))
            self.write_event(connection, workspace_id, actor, "key.revoked", key_id, row["name"])
        return True

    # ---- Audit log -------------------------------------------------------------------------

    @staticmethod
    def write_event(connection: sqlite3.Connection, workspace_id: str, actor: "Actor", action: str, target_id: str,
                    summary: str) -> None:
        """Append one event. Nothing in the app changes or deletes one, except deleting its workspace or a person's address."""
        connection.execute(
            "INSERT INTO audit_events(workspace_id, at, actor_kind, actor_id, actor_name, action, target_id, summary) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (workspace_id, now(), *actor, action, target_id, summary[:300]))

    def events(self, workspace_id: str, limit: int | None = 50, before: int | None = None, area: str | None = None) -> list[AuditEvent]:
        """Newest first. A person's name is looked up now, so a deleted account leaves no name behind."""
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT audit_events.id, at, action, target_id, summary, CASE actor_kind
                       WHEN 'user' THEN COALESCE(NULLIF(users.name, ''), users.email, 'Former member')
                       WHEN 'key' THEN 'API key: ' || actor_name WHEN 'operator' THEN 'SignalOps' ELSE 'Local user' END AS actor
                   FROM audit_events LEFT JOIN users ON users.id=actor_id
                   WHERE workspace_id=? AND (? IS NULL OR audit_events.id < ?) AND (? IS NULL OR action LIKE ? || '.%')
                   ORDER BY audit_events.id DESC LIMIT ?""",
                (workspace_id, before, before, area, area, -1 if limit is None else limit)).fetchall()
        return [AuditEvent(**dict(row)) for row in rows]

    # ---- Single sign-on ----------------------------------------------------------------------

    @staticmethod
    def domains(connection: sqlite3.Connection, company_id: str) -> list[str]:
        return [row[0] for row in connection.execute("SELECT domain FROM company_domains WHERE company_id=? ORDER BY domain", (company_id,))]

    @staticmethod
    def sso(connection: sqlite3.Connection, company_id: str) -> SsoConfig | None:
        row = connection.execute("SELECT * FROM company_sso WHERE company_id=?", (company_id,)).fetchone()
        return SsoConfig(**dict(row)) if row else None

    def sso_for(self, connection: sqlite3.Connection, domain: str) -> tuple[SsoConfig, bool] | None:
        """The single sign-on an approved domain uses, and whether its company is active."""
        row = connection.execute("SELECT company_id, status FROM company_domains JOIN companies ON companies.id=company_id WHERE domain=?",
                                 (domain,)).fetchone()
        found = self.sso(connection, row["company_id"]) if row else None
        return (found, row["status"] == "active") if found else None

    def _sso_facts(self, company_id: str) -> dict:
        """What the operator sees of it."""
        with self.connect() as connection:
            found = self.sso(connection, company_id)
            return {"domains": self.domains(connection, company_id), "sso_issuer": found.issuer if found else "",
                    "sso_required": bool(found and found.required)}

    @staticmethod
    def save_sso(connection: sqlite3.Connection, config: SsoConfig) -> None:
        connection.execute("INSERT OR REPLACE INTO company_sso(company_id, issuer, client_id, sealed, version, role, required, proven) "
                           "VALUES (:company_id, :issuer, :client_id, :sealed, :version, :role, :required, :proven)", config.model_dump())

    @staticmethod
    def delete_sso(connection: sqlite3.Connection, company_id: str) -> bool:
        return connection.execute("DELETE FROM company_sso WHERE company_id=?", (company_id,)).rowcount > 0

    def write_company_event(self, connection: sqlite3.Connection, company_id: str, actor: "Actor", action: str, summary: str) -> None:
        """The same event in the audit log of each of a company's workspaces."""
        for workspace in connection.execute("SELECT id FROM workspaces WHERE company_id=?", (company_id,)).fetchall():
            self.write_event(connection, workspace[0], actor, action, company_id, summary)

    @staticmethod
    def domain_holder(connection: sqlite3.Connection, domain: str) -> tuple[str, str] | None:
        """The id and name of the company a domain is approved for."""
        row = connection.execute("SELECT id, name FROM company_domains JOIN companies ON companies.id=company_id WHERE domain=?", (domain,)).fetchone()
        return (row[0], row[1]) if row else None

    @staticmethod
    def add_domain(connection: sqlite3.Connection, company_id: str, domain: str) -> None:
        connection.execute("INSERT INTO company_domains VALUES (?, ?, ?)", (domain, company_id, now()))

    @staticmethod
    def delete_domain(connection: sqlite3.Connection, company_id: str, domain: str) -> bool:
        return connection.execute("DELETE FROM company_domains WHERE company_id=? AND domain=?", (company_id, domain)).rowcount > 0

    @staticmethod
    def domain_codes(connection: sqlite3.Connection, company_id: str, time: str) -> dict[str, str]:
        """The domains a company is proving, each with its code."""
        return {row["domain"]: row["code"] for row in connection.execute(
            "SELECT domain, code FROM domain_codes WHERE company_id=? AND expires_at > ? ORDER BY domain", (company_id, time))}

    @staticmethod
    def add_domain_code(connection: sqlite3.Connection, company_id: str, domain: str, code: str, expires_at: str) -> None:
        connection.execute("INSERT OR REPLACE INTO domain_codes VALUES (?, ?, ?, ?)", (company_id, domain, code, expires_at))

    @staticmethod
    def delete_domain_code(connection: sqlite3.Connection, company_id: str, domain: str) -> bool:
        return connection.execute("DELETE FROM domain_codes WHERE company_id=? AND domain=?", (company_id, domain)).rowcount > 0

    @staticmethod
    def shorten_sessions(connection: sqlite3.Connection, domain: str, until: str, keep_email: str) -> None:
        """Sessions of everyone at an email domain, except one address, end by a time at the latest."""
        connection.execute("UPDATE sessions SET expires_at=? WHERE expires_at > ? AND user_id IN "
                           "(SELECT id FROM users WHERE substr(email, instr(email, '@') + 1)=? AND email != ?)", (until, until, domain, keep_email))

    @staticmethod
    def add_sso_state(connection: sqlite3.Connection, digest: str, state: SsoState, expires_at: str) -> None:
        connection.execute("INSERT INTO sso_states VALUES (?, ?, ?, ?)", (digest, state.company_id, state.model_dump_json(), expires_at))

    @staticmethod
    def take_sso_state(connection: sqlite3.Connection, digest: str, time: str) -> SsoState | None:
        """The sign-in a state belongs to. It is gone afterwards, so it works once."""
        row = connection.execute("SELECT payload, expires_at FROM sso_states WHERE digest=?", (digest,)).fetchone()
        connection.execute("DELETE FROM sso_states WHERE digest=?", (digest,))
        return SsoState.model_validate_json(row["payload"]) if row and row["expires_at"] > time else None

    @staticmethod
    def company_workspaces(connection: sqlite3.Connection, company_id: str, user_id: str) -> list[str]:
        """The company's workspaces a person belongs to."""
        return [row[0] for row in connection.execute(
            "SELECT workspace_id FROM memberships JOIN workspaces ON workspaces.id=workspace_id WHERE company_id=? AND user_id=?", (company_id, user_id))]

    @staticmethod
    def remember_removal(connection: sqlite3.Connection, workspace_id: str, email: str) -> None:
        """Someone removed from a company, or who left, is not added again by single sign-on. Only a hash is kept."""
        connection.execute("INSERT OR IGNORE INTO sso_removed SELECT company_id, ? FROM workspaces WHERE id=? AND company_id IS NOT NULL",
                           (hashlib.sha256(email.encode()).hexdigest(), workspace_id))

    @staticmethod
    def forget_removal(connection: sqlite3.Connection, workspace_id: str, email: str) -> None:
        connection.execute("DELETE FROM sso_removed WHERE email_digest=? AND company_id=(SELECT company_id FROM workspaces WHERE id=?)",
                           (hashlib.sha256(email.encode()).hexdigest(), workspace_id))

    @staticmethod
    def was_removed(connection: sqlite3.Connection, company_id: str, email: str) -> bool:
        return connection.execute("SELECT 1 FROM sso_removed WHERE company_id=? AND email_digest=?",
                                  (company_id, hashlib.sha256(email.encode()).hexdigest())).fetchone() is not None

    # ---- Integrations ----------------------------------------------------------------------

    # ---- Live runs a month -------------------------------------------------------------------

    def set_live_limit(self, workspace_id: str, limit: int | None) -> None:
        with self.connect(write=True) as connection:
            connection.execute("UPDATE workspaces SET live_limit=? WHERE id=?", (limit, workspace_id))

    @staticmethod
    def use_live_run(connection: sqlite3.Connection, workspace_id: str) -> tuple[int, bool] | None:
        """Count one live run, or return the limit that is used up and whether it is the whole company's. Needs a write
        transaction. A demo visitor's workspace has no row, so nothing is counted: they have daily limits instead."""
        row = connection.execute(
            """SELECT live_limit, (SELECT count FROM live_usage WHERE workspace_id=workspaces.id AND month=?), company_id,
                      status, run_limit, (SELECT count FROM company_usage WHERE company_usage.company_id=companies.id AND month=?)
               FROM workspaces LEFT JOIN companies ON companies.id=company_id WHERE workspaces.id=?""",
            (month(), month(), workspace_id)).fetchone()
        if row is None:
            return None
        if row[2] and row[3] == "suspended":
            return 0, True
        if row[0] is not None and (row[1] or 0) >= row[0]:
            return row[0], False
        if row[2]:
            if (row[5] or 0) >= row[4]:
                return row[4], True
            connection.execute("INSERT INTO company_usage VALUES (?, ?, 1) ON CONFLICT(company_id, month) DO UPDATE SET count=count+1",
                               (row[2], month()))
        connection.execute("INSERT INTO live_usage VALUES (?, ?, 1) ON CONFLICT(workspace_id, month) DO UPDATE SET count=count+1",
                           (workspace_id, month()))
        return None

    @staticmethod
    def return_live_run(connection: sqlite3.Connection, workspace_id: str, day: str) -> None:
        """Undo one live run taken on `day`, in every count it was added to."""
        Store.remove_usage(connection, day, SERVICE)
        connection.execute("UPDATE live_usage SET count=MAX(count-1, 0) WHERE workspace_id=? AND month=?", (workspace_id, day[:7]))
        connection.execute("UPDATE company_usage SET count=MAX(count-1, 0) WHERE month=? AND company_id="
                           "(SELECT company_id FROM workspaces WHERE id=?)", (day[:7], workspace_id))

    def integration(self, workspace_id: str) -> str | None:
        """A workspace's integration settings, sealed (encrypted) by the caller."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT sealed FROM workspace_integrations WHERE workspace_id=?", (workspace_id,)
            ).fetchone()
        return row[0] if row else None

    def save_integration(self, workspace_id: str, sealed: str | None) -> None:
        with self.connect(write=True) as connection:
            if sealed is None:
                connection.execute("DELETE FROM workspace_integrations WHERE workspace_id=?", (workspace_id,))
            else:
                connection.execute(
                    "INSERT INTO workspace_integrations VALUES (?, ?) "
                    "ON CONFLICT(workspace_id) DO UPDATE SET sealed=excluded.sealed",
                    (workspace_id, sealed),
                )

    def campaign_ids(self, workspace_id: str, include_sample: bool = False) -> set[str]:
        """Campaigns of one workspace, plus the shared sample when asked (public mode)."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id FROM campaigns WHERE workspace_id=? OR (? AND json_extract(payload, '$.is_sample')=1)",
                (workspace_id, include_sample),
            )
            return {row[0] for row in rows}

    # ---- Runs and accounts (inside a caller's transaction) ---------------------------------

    @staticmethod
    def active_run_count(connection: sqlite3.Connection) -> int:
        return connection.execute("SELECT COUNT(*) FROM runs WHERE status IN ('queued', 'running')").fetchone()[0]

    @staticmethod
    def active_live_runs(connection: sqlite3.Connection) -> int:
        return connection.execute("SELECT COUNT(*) FROM runs JOIN campaigns ON campaigns.id=campaign_id "
                                  "WHERE mode='live' AND runs.status IN ('queued', 'running')").fetchone()[0]

    @staticmethod
    def spent(connection: sqlite3.Connection, month: str) -> int:
        """Millionths of a dollar that live research cost in a UTC month, for every company together."""
        return connection.execute("SELECT COALESCE(SUM(micros), 0) FROM spending WHERE substr(day, 1, 7)=?", (month,)).fetchone()[0]

    @staticmethod
    def add_spending(connection: sqlite3.Connection, day: str, owner: str, spent: Spent) -> None:
        connection.execute(
            "INSERT INTO spending VALUES (?, ?, ?, ?, ?) ON CONFLICT(day, owner) DO UPDATE SET micros=micros+excluded.micros, "
            "model_calls=model_calls+excluded.model_calls, searches=searches+excluded.searches",
            (day, owner, spent.micros, spent.model_calls, spent.searches))

    def add_measures(self, day: str, counts: dict[tuple[str, int], int], before: str) -> None:
        """Add to a day's counts, and delete the days before `before`."""
        with self.connect(write=True) as connection:
            connection.executemany("INSERT INTO measures VALUES (?, ?, ?, ?) ON CONFLICT(day, name, bucket) DO UPDATE SET count=count+excluded.count",
                                   [(day, name, bucket, count) for (name, bucket), count in counts.items()])
            connection.execute("DELETE FROM measures WHERE day < ?", (before,))

    def measures(self, since: str) -> dict[str, dict[int, int]]:
        """Name to bucket to count, from a day on."""
        found: dict[str, dict[int, int]] = {}
        with self.connect() as connection:
            for name, bucket, count in connection.execute("SELECT name, bucket, SUM(count) FROM measures WHERE day >= ? GROUP BY name, bucket", (since,)):
                found.setdefault(name, {})[bucket] = count
        return found

    @staticmethod
    def running_count(connection: sqlite3.Connection) -> int:
        return connection.execute("SELECT COUNT(*) FROM runs WHERE status='running'").fetchone()[0]

    @staticmethod
    def company_active_runs(connection: sqlite3.Connection, company_id: str) -> int:
        return connection.execute(
            "SELECT COUNT(*) FROM runs JOIN campaigns ON campaigns.id=campaign_id JOIN workspaces ON workspaces.id=workspace_id "
            "WHERE company_id=? AND runs.status IN ('queued', 'running')", (company_id,)).fetchone()[0]

    @staticmethod
    def next_queued_run(connection: sqlite3.Connection) -> str | None:
        row = connection.execute("SELECT id FROM runs WHERE status='queued' ORDER BY place, rowid LIMIT 1").fetchone()
        return row[0] if row else None

    @staticmethod
    def join_queue(connection: sqlite3.Connection, run_id: str) -> None:
        """Put a run last in the queue. A retry keeps its row, so the row's age says nothing about how long it waited."""
        connection.execute("UPDATE runs SET place=(SELECT COALESCE(MAX(place), 0) + 1 FROM runs) WHERE id=?", (run_id,))

    @staticmethod
    def mark_charged(connection: sqlite3.Connection, run_id: str, day: str) -> None:
        """Remember the day a run was counted, so that returning it later credits the right day and month."""
        connection.execute("UPDATE runs SET charged_on=? WHERE id=?", (day, run_id))

    @staticmethod
    def has_active_run(connection: sqlite3.Connection, campaign_id: str | None = None) -> bool:
        if campaign_id is None:
            row = connection.execute("SELECT 1 FROM runs WHERE status IN ('queued', 'running')").fetchone()
        else:
            row = connection.execute(
                "SELECT 1 FROM runs WHERE campaign_id=? AND status IN ('queued', 'running')", (campaign_id,)
            ).fetchone()
        return row is not None

    @staticmethod
    def sample_is_running(connection: sqlite3.Connection) -> bool:
        return connection.execute(
            "SELECT 1 FROM runs JOIN campaigns ON campaigns.id=runs.campaign_id "
            "WHERE runs.status IN ('queued', 'running') AND json_extract(campaigns.payload, '$.is_sample')=1"
        ).fetchone() is not None

    @staticmethod
    def has_sample(connection: sqlite3.Connection) -> bool:
        return connection.execute("SELECT 1 FROM campaigns WHERE json_extract(payload, '$.is_sample')=1").fetchone() is not None

    @staticmethod
    def delete_sample(connection: sqlite3.Connection) -> None:
        connection.execute("DELETE FROM campaigns WHERE json_extract(payload, '$.is_sample')=1")

    @staticmethod
    def account_count(connection: sqlite3.Connection, campaign_id: str) -> int:
        return connection.execute("SELECT COUNT(*) FROM accounts WHERE campaign_id=?", (campaign_id,)).fetchone()[0]

    @staticmethod
    def account_ids(connection: sqlite3.Connection, campaign_id: str | None = None,
                    account_id: str | None = None) -> list[str]:
        rows = connection.execute(
            "SELECT id FROM accounts WHERE (? IS NULL OR campaign_id=?) AND (? IS NULL OR id=?)",
            (campaign_id, campaign_id, account_id, account_id),
        )
        return [row[0] for row in rows]

    # ---- Public demo usage and cleanup ------------------------------------------------------

    @staticmethod
    def usage(connection: sqlite3.Connection, day: str, key: str) -> int:
        row = connection.execute("SELECT count FROM usage WHERE day=? AND visitor=?", (day, key)).fetchone()
        return row[0] if row else 0

    @staticmethod
    def add_usage(connection: sqlite3.Connection, day: str, key: str) -> None:
        connection.execute(
            "INSERT INTO usage (day, visitor, count) VALUES (?, ?, 1) "
            "ON CONFLICT(day, visitor) DO UPDATE SET count=count+1",
            (day, key),
        )

    def count_once_more(self, key: str, limit: int) -> bool:
        """Count one use of something today, unless `limit` was reached. Returns whether it was counted."""
        day = now()[:10]
        with self.connect(write=True) as connection:
            if self.usage(connection, day, key) >= limit:
                return False
            self.add_usage(connection, day, key)
        return True

    @staticmethod
    def remove_usage(connection: sqlite3.Connection, day: str, key: str) -> None:
        connection.execute("UPDATE usage SET count=MAX(count-1, 0) WHERE day=? AND visitor=?", (day, key))

    @staticmethod
    def delete_visitor_data(connection: sqlite3.Connection, created_before: str, usage_before: str) -> int:
        """Public mode: visitor campaigns and unused generated profiles older than the cutoff, and old usage rows.
        Campaigns with a queued or running run are kept until it ends. Returns the number of campaigns deleted."""
        deleted = connection.execute(
            "DELETE FROM campaigns WHERE json_extract(payload, '$.is_sample')=0 AND created_at < ? "
            "AND workspace_id NOT IN (SELECT workspace_id FROM memberships) "
            "AND id NOT IN (SELECT campaign_id FROM runs WHERE status IN ('queued', 'running'))",
            (created_before,),
        ).rowcount
        connection.execute("DELETE FROM usage WHERE day < ?", (usage_before,))
        connection.execute(
            "DELETE FROM seller_profiles WHERE created_at < ? "
            "AND workspace_id NOT IN (SELECT workspace_id FROM memberships) "
            "AND id NOT IN (SELECT json_extract(payload, '$.seller_profile') FROM campaigns)",
            (created_before,),
        )
        connection.execute("DELETE FROM scouts WHERE created_at < ? AND workspace_id NOT IN (SELECT id FROM workspaces)", (created_before,))
        connection.execute("DELETE FROM writing_rules WHERE updated_at < ? AND workspace_id NOT IN (SELECT id FROM workspaces)", (created_before,))
        return deleted

    def delete_left_visitors(self, created_before: str, usage_before: str) -> int:
        """On a server that used to be the public demo: what its visitors made, and old usage rows. A visitor's
        workspace has no row, so nothing that belongs to a real workspace can match."""
        theirs = "created_at < ? AND workspace_id NOT IN (SELECT id FROM workspaces)"
        with self.connect() as connection:
            if not any(connection.execute(query, (value,)).fetchone() for query, value in (
                    (f"SELECT 1 FROM campaigns WHERE {theirs}", created_before), (f"SELECT 1 FROM seller_profiles WHERE {theirs}", created_before),
                    (f"SELECT 1 FROM scouts WHERE {theirs}", created_before),
                    (f"SELECT 1 FROM writing_rules WHERE {theirs.replace('created_at', 'updated_at')}", created_before),
                    ("SELECT 1 FROM usage WHERE day < ?", usage_before))):
                return 0
        with self.connect(write=True) as connection:
            deleted = connection.execute(
                f"DELETE FROM campaigns WHERE {theirs} AND json_extract(payload, '$.is_sample')=0 "
                "AND id NOT IN (SELECT campaign_id FROM runs WHERE status IN ('queued', 'running'))", (created_before,)).rowcount
            connection.execute(f"DELETE FROM seller_profiles WHERE {theirs} AND id NOT IN "
                               "(SELECT json_extract(payload, '$.seller_profile') FROM campaigns)", (created_before,))
            connection.execute(f"DELETE FROM scouts WHERE {theirs}", (created_before,))
            connection.execute(f"DELETE FROM writing_rules WHERE {theirs.replace('created_at', 'updated_at')}", (created_before,))
            connection.execute("DELETE FROM usage WHERE day < ?", (usage_before,))
        return deleted

    # ---- Writing rules ------------------------------------------------------------------------

    @staticmethod
    def read_writing_rules(connection: sqlite3.Connection, workspace_id: str) -> WritingRules:
        row = connection.execute("SELECT payload FROM writing_rules WHERE workspace_id=?", (workspace_id,)).fetchone()
        return WritingRules.model_validate_json(row[0]) if row else WritingRules()

    def writing_rules(self, workspace_id: str) -> WritingRules:
        with self.connect() as connection:
            return self.read_writing_rules(connection, workspace_id)

    @staticmethod
    def write_writing_rules(connection: sqlite3.Connection, workspace_id: str, rules: WritingRules) -> None:
        connection.execute("INSERT INTO writing_rules VALUES (?, ?, ?) ON CONFLICT(workspace_id) DO UPDATE SET "
                           "updated_at=excluded.updated_at, payload=excluded.payload", (workspace_id, now(), rules.model_dump_json()))

    @staticmethod
    def waiting_drafts(connection: sqlite3.Connection, workspace_id: str, include_sample: bool) -> list[Draft]:
        """The workspace's drafts nobody has approved."""
        rows = connection.execute(
            "SELECT drafts.payload FROM drafts JOIN accounts ON accounts.id=drafts.account_id "
            "JOIN campaigns ON campaigns.id=accounts.campaign_id WHERE campaigns.workspace_id=? "
            "AND json_extract(drafts.payload, '$.status')='pending' AND (? OR json_extract(campaigns.payload, '$.is_sample')=0)",
            (workspace_id, include_sample))
        return [Draft.model_validate_json(row[0]) for row in rows]

    # ---- Scouts and what people say about signals ----------------------------------------------

    def scouts(self, workspace_id: str) -> list[Scout]:
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM scouts WHERE workspace_id=? ORDER BY created_at, rowid", (workspace_id,))
            return [Scout.model_validate_json(row[0]) for row in rows]

    def add_scout(self, workspace_id: str, scout: Scout, limit: int) -> bool:
        """False when the workspace has `limit` of them. Counted and inserted together."""
        with self.connect(write=True) as connection:
            if connection.execute("SELECT COUNT(*) FROM scouts WHERE workspace_id=?", (workspace_id,)).fetchone()[0] >= limit:
                return False
            connection.execute("INSERT INTO scouts VALUES (?, ?, ?, ?)", (scout.id, workspace_id, scout.created_at, scout.model_dump_json()))
            return True

    def update_scout(self, workspace_id: str, scout: Scout) -> bool:
        with self.connect(write=True) as connection:
            return connection.execute("UPDATE scouts SET payload=? WHERE id=? AND workspace_id=?",
                                      (scout.model_dump_json(), scout.id, workspace_id)).rowcount > 0

    def delete_scout(self, workspace_id: str, scout_id: str) -> bool:
        """Delete it and take it out of the workspace's campaigns."""
        with self.connect(write=True) as connection:
            if not connection.execute("DELETE FROM scouts WHERE id=? AND workspace_id=?", (scout_id, workspace_id)).rowcount:
                return False
            for row in connection.execute("SELECT payload FROM campaigns WHERE workspace_id=?", (workspace_id,)).fetchall():
                campaign = Campaign.model_validate_json(row[0])
                if scout_id in campaign.agents:
                    campaign.agents.remove(scout_id)
                    self.write_campaign(connection, campaign)
            return True

    def steps(self, within: set[str], limit: int = 2000) -> list[tuple[Step, str]]:
        """The latest steps of these campaigns with their campaign ids, newest first."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT steps.payload, campaign_id FROM steps JOIN runs ON runs.id=run_id "
                "WHERE campaign_id IN (SELECT value FROM json_each(?)) ORDER BY steps.rowid DESC LIMIT ?", (json.dumps(sorted(within)), limit))
            return [(Step.model_validate_json(row[0]), row[1]) for row in rows]

    @staticmethod
    def set_verdict(connection: sqlite3.Connection, verdict: Verdict) -> None:
        connection.execute("INSERT INTO signal_verdicts VALUES (?, ?, ?) ON CONFLICT(account_id, signal_id) DO UPDATE SET payload=excluded.payload",
                           (verdict.account_id, verdict.signal_id, verdict.model_dump_json()))

    @staticmethod
    def clear_verdict(connection: sqlite3.Connection, account_id: str, signal_id: str) -> None:
        connection.execute("DELETE FROM signal_verdicts WHERE account_id=? AND signal_id=?", (account_id, signal_id))

    def verdicts(self, account_id: str) -> list[Verdict]:
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM signal_verdicts WHERE account_id=?", (account_id,))
            return [Verdict.model_validate_json(row[0]) for row in rows]

    def verdicts_in(self, within: set[str]) -> list[Verdict]:
        """What people said about the signals of these campaigns."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT signal_verdicts.payload FROM signal_verdicts JOIN accounts ON accounts.id=account_id "
                "WHERE campaign_id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(within)),))
            return [Verdict.model_validate_json(row[0]) for row in rows]

    def drafts_in(self, within: set[str]) -> list[Draft]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT drafts.payload FROM drafts JOIN accounts ON accounts.id=account_id "
                "WHERE campaign_id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(within)),))
            return [Draft.model_validate_json(row[0]) for row in rows]

    # ---- What happened to messages -----------------------------------------------------------

    @staticmethod
    def read_outcome(connection: sqlite3.Connection, draft_id: str) -> Outcome | None:
        row = connection.execute("SELECT * FROM outcomes WHERE draft_id=?", (draft_id,)).fetchone()
        return Outcome(**dict(row)) if row else None

    @staticmethod
    def write_outcome(connection: sqlite3.Connection, outcome: Outcome) -> None:
        connection.execute("INSERT OR REPLACE INTO outcomes(draft_id, account_id, version, channel, signal, kind, recorded_at, actor) "
                           "VALUES (:draft_id, :account_id, :version, :channel, :signal, :kind, :recorded_at, :actor)", outcome.model_dump())

    @staticmethod
    def clear_outcome(connection: sqlite3.Connection, draft_id: str) -> None:
        connection.execute("DELETE FROM outcomes WHERE draft_id=?", (draft_id,))

    def outcomes(self, account_id: str) -> list[Outcome]:
        with self.connect() as connection:
            return [Outcome(**dict(row)) for row in connection.execute("SELECT * FROM outcomes WHERE account_id=? ORDER BY recorded_at, draft_id", (account_id,))]

    def outcomes_in(self, within: set[str]) -> list[Outcome]:
        """What happened to the messages of these campaigns, oldest first."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT outcomes.* FROM outcomes JOIN accounts ON accounts.id=account_id WHERE campaign_id IN (SELECT value FROM json_each(?)) "
                "ORDER BY recorded_at, draft_id", (json.dumps(sorted(within)),))
            return [Outcome(**dict(row)) for row in rows]

    def results(self, within: set[str]) -> Results:
        """Count what happened in these campaigns. Simulated ones are practice, so a live one among them leaves them out."""
        with self.snapshot() as connection:
            modes = {row[0]: row[1] for row in connection.execute(
                "SELECT id, mode FROM campaigns WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(within)),))}
            live = "live" in modes.values()
            counted = json.dumps(sorted(key for key, mode in modes.items() if mode == "live" or not live))
            approved = connection.execute(
                "SELECT COUNT(*) FROM drafts JOIN accounts ON accounts.id=account_id WHERE campaign_id IN (SELECT value FROM json_each(?)) "
                "AND json_extract(drafts.payload, '$.status')='approved' AND channel IN (SELECT value FROM json_each(?))", (counted, json.dumps(SENT_CHANNELS))).fetchone()[0]
            rows = connection.execute(
                "SELECT signal, channel, kind, COUNT(*) FROM outcomes JOIN accounts ON accounts.id=account_id "
                "WHERE campaign_id IN (SELECT value FROM json_each(?)) GROUP BY signal, channel, kind", (counted,)).fetchall()
        total, signals, channels = ResultCounts(), {}, {}  # type: tuple[ResultCounts, dict[str, ResultRow], dict[str, ResultRow]]
        for signal, channel, kind, number in rows:
            name = signal or "No dated signal"
            for row in (total, signals.setdefault(name, ResultRow(name=name)), channels.setdefault(channel, ResultRow(name=channel))):
                row.sent += number
                row.replied += number if kind != "sent" else 0
                row.meetings += number if kind == "meeting" else 0
                row.declined += number if kind == "declined" else 0

        def ordered(found: dict[str, ResultRow]) -> list[ResultRow]:
            return sorted(found.values(), key=lambda item: (-item.sent, item.name.casefold()))

        return Results(**total.model_dump(), approved=approved, by_signal=ordered(signals), by_channel=ordered(channels), simulated=bool(modes) and not live)

    # ---- Contacts --------------------------------------------------------------------------

    def contacts(self, account_id: str) -> list[Contact]:
        with self.connect() as connection:
            return self.read_contacts(connection, account_id)

    @staticmethod
    def read_contacts(connection: sqlite3.Connection, account_id: str) -> list[Contact]:
        rows = connection.execute("SELECT payload FROM contacts WHERE account_id=? ORDER BY rowid", (account_id,))
        return [Contact.model_validate_json(row[0]) for row in rows]

    @staticmethod
    def read_contact(connection: sqlite3.Connection, contact_id: str) -> Contact | None:
        row = connection.execute("SELECT payload FROM contacts WHERE id=?", (contact_id,)).fetchone()
        return Contact.model_validate_json(row[0]) if row else None

    def contacts_searched_at(self, account_id: str) -> str | None:
        with self.connect() as connection:
            row = connection.execute("SELECT at FROM contact_searches WHERE account_id=?", (account_id,)).fetchone()
        return row[0] if row else None

    def save_contacts(self, workspace_id: str, account_id: str, people: Sequence[Contact], time: str) -> int | None:
        """Save what a search found, merged by address. Returns how many were kept, or None when the account is gone.
        The do-not-contact list is read in the same transaction, so someone added to it meanwhile is not stored."""
        with self.connect(write=True) as connection:
            if not connection.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
                return None
            values = {item.value for item in self.suppressions(connection, workspace_id)}
            known = {item.email: item for item in self.read_contacts(connection, account_id)}
            kept = [person for person in people if not self.is_suppressed(values, person.email)]
            for person in kept:
                earlier = known.get(person.email)
                if earlier:  # Someone chosen stays chosen, unless their address turned out not to work.
                    person = person.model_copy(update={"id": earlier.id, "chosen": earlier.chosen and person.verification != "invalid"})
                connection.execute("INSERT INTO contacts VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                                   (person.id, account_id, person.email, person.model_dump_json()))
            connection.execute("INSERT INTO contact_searches VALUES (?, ?) ON CONFLICT(account_id) DO UPDATE SET at=excluded.at", (account_id, time))
            return len(kept)

    def choose_contact(self, connection: sqlite3.Connection, contact: Contact, chosen: bool) -> None:
        """At most one contact of an account is chosen."""
        for item in self.read_contacts(connection, contact.account_id):
            wanted = chosen if item.id == contact.id else item.chosen and not chosen
            if item.chosen != wanted:
                connection.execute("UPDATE contacts SET payload=? WHERE id=?", (item.model_copy(update={"chosen": wanted}).model_dump_json(), item.id))

    @staticmethod
    def delete_contact(connection: sqlite3.Connection, contact_id: str) -> bool:
        return connection.execute("DELETE FROM contacts WHERE id=?", (contact_id,)).rowcount > 0

    @staticmethod
    def suppressions(connection: sqlite3.Connection, workspace_id: str) -> list[Suppression]:
        rows = connection.execute("SELECT value, added_at FROM do_not_contact WHERE workspace_id=? ORDER BY added_at DESC, value", (workspace_id,))
        return [Suppression(**dict(row)) for row in rows]

    @staticmethod
    def is_suppressed(values: set[str], email: str) -> bool:
        """Whether a do-not-contact list covers an address: itself, its domain, or a domain above that."""
        labels = email.rpartition("@")[2].split(".")
        return email in values or any(".".join(labels[index:]) in values for index in range(len(labels)))

    def suppress(self, connection: sqlite3.Connection, workspace_id: str, value: str) -> Suppression:
        """Add a value to the workspace's list and delete every contact it covers, in all its accounts."""
        connection.execute("INSERT OR IGNORE INTO do_not_contact VALUES (?, ?, ?)", (workspace_id, value, now()))
        rows = connection.execute("SELECT contacts.id, email FROM contacts JOIN accounts ON accounts.id=account_id "
                                  "JOIN campaigns ON campaigns.id=campaign_id WHERE workspace_id=?", (workspace_id,)).fetchall()
        for row in rows:
            if self.is_suppressed({value}, row["email"]):
                self.delete_contact(connection, row["id"])
        row = connection.execute("SELECT value, added_at FROM do_not_contact WHERE workspace_id=? AND value=?", (workspace_id, value)).fetchone()
        return Suppression(**dict(row))

    def unsuppress(self, workspace_id: str, value: str) -> bool:
        with self.connect(write=True) as connection:
            return connection.execute("DELETE FROM do_not_contact WHERE workspace_id=? AND value=?", (workspace_id, value)).rowcount > 0

    # ---- CRM -------------------------------------------------------------------------------

    def save_crm_sync(self, sync: CrmSync) -> None:
        with self.connect(write=True) as connection:
            connection.execute(
                "INSERT OR IGNORE INTO crm_syncs VALUES (?, ?, ?, ?)",
                (sync.draft_id, sync.version, sync.account_id, sync.model_dump_json()),
            )

    def crm_sync(self, draft_id: str, version: int) -> CrmSync | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM crm_syncs WHERE draft_id=? AND version=?", (draft_id, version)
            ).fetchone()
        return CrmSync.model_validate_json(row[0]) if row else None

    def crm_syncs(self, account_id: str) -> list[CrmSync]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM crm_syncs WHERE account_id=? ORDER BY rowid DESC", (account_id,)
            ).fetchall()
        return [CrmSync.model_validate_json(row[0]) for row in rows]

    # ---- Monitoring -----------------------------------------------------------------------

    def save_watch(self, watch: Watch) -> None:
        with self.connect(write=True) as connection:
            self.write_watch(connection, watch)

    @staticmethod
    def write_watch(connection: sqlite3.Connection, watch: Watch) -> None:
        connection.execute(
            "INSERT INTO watches VALUES (?, ?) ON CONFLICT(campaign_id) DO UPDATE SET payload=excluded.payload",
            (watch.campaign_id, watch.model_dump_json()),
        )

    def update_watch(self, watch: Watch) -> bool:
        """Change an existing watch only: a tick must never re-create one that was just removed."""
        with self.connect(write=True) as connection:
            cursor = connection.execute(
                "UPDATE watches SET payload=? WHERE campaign_id=?", (watch.model_dump_json(), watch.campaign_id)
            )
            return cursor.rowcount > 0

    def watch(self, campaign_id: str) -> Watch | None:
        with self.connect() as connection:
            row = connection.execute("SELECT payload FROM watches WHERE campaign_id=?", (campaign_id,)).fetchone()
        return Watch.model_validate_json(row[0]) if row else None

    def watches(self) -> list[Watch]:
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM watches ORDER BY json_extract(payload, '$.next_at')")
            return [Watch.model_validate_json(row[0]) for row in rows]

    def delete_watch(self, campaign_id: str) -> bool:
        with self.connect(write=True) as connection:
            return connection.execute("DELETE FROM watches WHERE campaign_id=?", (campaign_id,)).rowcount > 0

    @staticmethod
    def write_alerts(connection: sqlite3.Connection, alerts: Sequence[Alert]) -> None:
        """Insert once: a retried stage produces the same ids and adds nothing."""
        connection.executemany(
            "INSERT OR IGNORE INTO alerts(id, campaign_id, created_at, read, payload) VALUES (?, ?, ?, 0, ?)",
            [(item.id, item.campaign_id, item.created_at, item.model_dump_json(exclude={"read"})) for item in alerts],
        )

    def take_undelivered(self, run_id: str) -> list[Alert]:
        """A run's alerts not yet handed to delivery, marked as handed over in the same transaction."""
        with self.connect(write=True) as connection:
            rows = connection.execute(
                "SELECT id, payload FROM alerts WHERE delivered=0 AND json_extract(payload, '$.run_id')=? "
                "ORDER BY created_at, rowid", (run_id,),
            ).fetchall()
            connection.executemany("UPDATE alerts SET delivered=1 WHERE id=?", [(row[0],) for row in rows])
        return [Alert.model_validate_json(row[1]) for row in rows]

    def alerts(self, campaign_id: str | None = None, unread: bool = False, run_id: str | None = None,
               limit: int = 200, within: set[str] | None = None) -> list[Alert]:
        clauses: list[str] = []
        values: list[str] = []
        if within is not None:
            clauses.append("campaign_id IN (SELECT value FROM json_each(?))")
            values.append(json.dumps(sorted(within)))
        if campaign_id:
            clauses.append("campaign_id=?")
            values.append(campaign_id)
        if unread:
            clauses.append("read=0")
        if run_id:
            clauses.append("json_extract(payload, '$.run_id')=?")
            values.append(run_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload, read FROM alerts" + where + " ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (*values, limit),
            ).fetchall()
        return [Alert.model_validate_json(row[0]).model_copy(update={"read": bool(row[1])}) for row in rows]

    def mark_alerts_read(self, campaign_ids: Sequence[str] | None = None) -> int:
        """Mark alerts read: those of the given campaigns, or every alert when no list is given."""
        with self.connect(write=True) as connection:
            if campaign_ids is None:
                return connection.execute("UPDATE alerts SET read=1 WHERE read=0").rowcount
            return sum(
                connection.execute("UPDATE alerts SET read=1 WHERE read=0 AND campaign_id=?", (item,)).rowcount
                for item in campaign_ids
            )

    def save_seller_profile(self, profile: SellerProfile, owner: str | None,
                            workspace_id: str = DEFAULT_WORKSPACE) -> None:
        with self.connect(write=True) as connection:
            connection.execute(
                "INSERT INTO seller_profiles(id, owner, created_at, payload, workspace_id) VALUES (?, ?, ?, ?, ?)",
                (profile.id, owner, now(), profile.model_dump_json(), workspace_id),
            )

    def update_seller_profile(self, profile: SellerProfile) -> None:
        with self.connect(write=True) as connection:
            connection.execute("UPDATE seller_profiles SET payload=? WHERE id=?", (profile.model_dump_json(), profile.id))

    def delete_seller_profile(self, profile_id: str) -> None:
        with self.connect(write=True) as connection:
            connection.execute("DELETE FROM seller_profiles WHERE id=?", (profile_id,))

    def profile_usage(self, profile_id: str) -> tuple[int, int]:
        """(campaigns that use the profile, of which have a queued or running run)."""
        with self.connect() as connection:
            row = connection.execute(
                """SELECT COUNT(*), COALESCE(SUM(EXISTS(SELECT 1 FROM runs WHERE runs.campaign_id=campaigns.id
                          AND runs.status IN ('queued', 'running'))), 0)
                   FROM campaigns WHERE json_extract(payload, '$.seller_profile')=?""",
                (profile_id,),
            ).fetchone()
        return row[0], row[1]

    def seller_profile(self, profile_id: str) -> tuple[SellerProfile, str] | None:
        """A generated profile and the workspace it belongs to."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT workspace_id, payload FROM seller_profiles WHERE id=?", (profile_id,)
            ).fetchone()
        return (SellerProfile.model_validate_json(row["payload"]), row["workspace_id"]) if row else None

    def seller_profiles(self, workspace_id: str | None = None) -> list[SellerProfile]:
        """Generated profiles, newest first: all of them, or one workspace's."""
        query = "SELECT payload FROM seller_profiles" + ("" if workspace_id is None else " WHERE workspace_id=?")
        with self.connect() as connection:
            rows = connection.execute(
                query + " ORDER BY created_at DESC", () if workspace_id is None else (workspace_id,)
            ).fetchall()
        return [SellerProfile.model_validate_json(row["payload"]) for row in rows]

    def campaigns(self, workspace_id: str | None = None, include_sample: bool = False) -> list[Campaign]:
        """Campaigns, newest first: all of them, or one workspace's (plus the shared sample when asked)."""
        where, values = "", ()  # type: tuple[str, tuple[str | bool, ...]]
        if workspace_id is not None:
            where = " WHERE workspace_id=? OR (? AND json_extract(payload, '$.is_sample')=1)"
            values = (workspace_id, include_sample)
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM campaigns" + where + " ORDER BY created_at DESC, rowid DESC", values)
            return [Campaign.model_validate_json(row[0]) for row in rows]

    def campaign(self, campaign_id: str) -> Campaign | None:
        with self.connect() as connection:
            return self.read_campaign(connection, campaign_id)

    def read_campaign(self, connection: sqlite3.Connection, campaign_id: str) -> Campaign | None:
        row = connection.execute("SELECT payload FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        return Campaign.model_validate_json(row[0]) if row else None

    def create_campaign(self, payload: CampaignInput, sample: bool = False, owner: str | None = None,
                        workspace_id: str = DEFAULT_WORKSPACE) -> Campaign:
        campaign = Campaign(**payload.model_dump(), id=str(uuid4()), created_at=now(), is_sample=sample, owner=owner,
                            workspace_id=workspace_id)
        with self.connect(write=True) as connection:
            self.insert_campaign(connection, campaign)
        return campaign

    @staticmethod
    def insert_campaign(connection: sqlite3.Connection, campaign: Campaign) -> None:
        connection.execute(
            "INSERT INTO campaigns(id, created_at, mode, payload, workspace_id) VALUES (?, ?, ?, ?, ?)",
            (campaign.id, campaign.created_at, campaign.mode, campaign.model_dump_json(), campaign.workspace_id),
        )

    @staticmethod
    def write_campaign(connection: sqlite3.Connection, campaign: Campaign) -> None:
        connection.execute(
            "UPDATE campaigns SET payload=? WHERE id=?", (campaign.model_dump_json(), campaign.id)
        )

    def accounts(self, campaign_id: str | None = None, within: set[str] | None = None) -> list[AccountSummary]:
        """Account summaries, best first: of one campaign, or all, limited to the campaign ids in `within`."""
        with self.connect() as connection:
            if campaign_id:
                rows = connection.execute("SELECT campaign_id, payload FROM accounts WHERE campaign_id=?", (campaign_id,))
            else:
                rows = connection.execute("SELECT campaign_id, payload FROM accounts")
            result = []
            for row in rows:
                if within is not None and row[0] not in within:
                    continue
                account = Account.model_validate_json(row[1])
                account.outreach_status = self.outreach_status(connection, account.id)
                result.append(AccountSummary(**account.model_dump(include=set(AccountSummary.model_fields))))
            return sorted(result, key=lambda item: (-item.score, item.name.casefold()))

    def account(self, account_id: str) -> Account | None:
        with self.connect() as connection:
            return self.read_account(connection, account_id)

    @classmethod
    def read_account(cls, connection: sqlite3.Connection, account_id: str) -> Account | None:
        row = connection.execute("SELECT payload FROM accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            return None
        account = Account.model_validate_json(row[0])
        account.drafts = cls.read_drafts(connection, account_id)
        statuses = [draft.status for draft in account.drafts]
        account.outreach_status = cls.summarize_outreach(statuses)
        return account

    @staticmethod
    def write_account(connection: sqlite3.Connection, account: Account) -> None:
        account.updated_at = now()
        connection.execute(
            """INSERT INTO accounts VALUES (?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
            (account.id, account.campaign_id, account.domain, account.model_dump_json(exclude={"drafts"})),
        )

    @staticmethod
    def summarize_outreach(statuses: Sequence[str]) -> str:
        if not statuses:
            return "pending"
        return "approved" if "approved" in statuses else "awaiting_review"

    @classmethod
    def outreach_status(cls, connection: sqlite3.Connection, account_id: str) -> str:
        rows = connection.execute("SELECT json_extract(payload, '$.status') FROM drafts WHERE account_id=?", (account_id,))
        return cls.summarize_outreach([row[0] for row in rows])

    @staticmethod
    def read_drafts(connection: sqlite3.Connection, account_id: str) -> list[Draft]:
        rows = connection.execute("SELECT payload FROM drafts WHERE account_id=? ORDER BY rowid", (account_id,))
        return [Draft.model_validate_json(row[0]) for row in rows]

    @staticmethod
    def read_draft(connection: sqlite3.Connection, draft_id: str) -> Draft | None:
        row = connection.execute("SELECT payload FROM drafts WHERE id=?", (draft_id,)).fetchone()
        return Draft.model_validate_json(row[0]) if row else None

    @staticmethod
    def write_draft(connection: sqlite3.Connection, draft: Draft) -> None:
        connection.execute(
            """INSERT INTO drafts VALUES (?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
            (draft.id, draft.account_id, draft.channel, draft.model_dump_json()),
        )

    def runs(self, campaign_id: str | None = None, within: set[str] | None = None) -> list[Run]:
        """Runs, newest first: of one campaign, or all, limited to the campaign ids in `within`."""
        with self.connect() as connection:
            if campaign_id:
                rows = connection.execute(
                    "SELECT id, campaign_id FROM runs WHERE campaign_id=? ORDER BY started_at DESC, rowid DESC",
                    (campaign_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, campaign_id FROM runs ORDER BY started_at DESC, rowid DESC"
                ).fetchall()
            return [run for row in rows if (within is None or row[1] in within)
                    and (run := self.read_run(connection, row[0])) is not None]

    def latest_run_id(self, connection: sqlite3.Connection, campaign_id: str) -> str | None:
        row = connection.execute(
            "SELECT id FROM runs WHERE campaign_id=? ORDER BY rowid DESC LIMIT 1", (campaign_id,)
        ).fetchone()
        return row[0] if row else None

    def run(self, run_id: str) -> Run | None:
        with self.connect() as connection:
            return self.read_run(connection, run_id)

    @staticmethod
    def read_run(connection: sqlite3.Connection, run_id: str) -> Run | None:
        row = connection.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        run = Run.model_validate_json(row[0])
        rows = connection.execute("SELECT payload FROM steps WHERE run_id=? ORDER BY scheduled", (run_id,))
        run.steps = [Step.model_validate_json(row[0]) for row in rows]
        return run

    @staticmethod
    def write_run(connection: sqlite3.Connection, run: Run) -> None:
        connection.execute(
            """INSERT INTO runs(id, campaign_id, started_at, status, payload) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET status=excluded.status, payload=excluded.payload""",
            (run.id, run.campaign_id, run.started_at, run.status, run.model_dump_json(exclude={"steps"})),
        )

    @staticmethod
    def write_step(connection: sqlite3.Connection, run_id: str, step: Step) -> None:
        connection.execute(
            """INSERT INTO steps (id, run_id, scheduled, payload)
               VALUES (?, ?, (SELECT COUNT(*) FROM steps WHERE run_id=?), ?)
               ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
            (step.id, run_id, run_id, step.model_dump_json()),
        )


# How a database moves from one version to the next. Add a step with the next number; never change one that has shipped.
# Steps run inside a transaction, so they must not commit or call executescript. The previous release must be able to use
# the result, because a rollback opens it. A step that breaks older releases must also set OLDEST_READER to the oldest
# version that still works, and those releases then refuse to start instead of failing on some rows.
MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [
    (1, Store._create_tables),
    (2, Store._add_service_tables),
    (3, Store._add_closing_tables),
    (4, Store._add_outcomes),
    (5, Store._add_domain_codes),
]
SCHEMA_VERSION = MIGRATIONS[-1][0]
