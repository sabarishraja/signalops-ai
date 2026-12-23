"""SQLite persistence for a single local worker."""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from .models import (
    Account, AccountSummary, Alert, Campaign, CampaignInput, CrmSync, Draft, Run, SellerProfile, Step, Watch, Workspace,
    now,
)

DEFAULT_WORKSPACE = "default"
VISITOR_PREFIX = "visitor-"

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL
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
    started_at TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS active_run_per_campaign ON runs(campaign_id) WHERE status IN ('running', 'queued');
CREATE TABLE IF NOT EXISTS usage (
    day TEXT NOT NULL, visitor TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(day, visitor)
);
CREATE TABLE IF NOT EXISTS seller_profiles (
    id TEXT PRIMARY KEY, owner TEXT, created_at TEXT NOT NULL, payload TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT 'default'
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
CREATE TABLE IF NOT EXISTS steps (
    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    scheduled INTEGER NOT NULL, payload TEXT NOT NULL
);
"""


def identifier(*parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, "/".join(parts)))


def visitor_workspace(visitor: str) -> str:
    """A public-mode visitor's anonymous workspace. It is derived from the salted hash and has no row."""
    return VISITOR_PREFIX + visitor[:24]


class WorkspaceBusy(Exception):
    """A campaign in the workspace has a queued or running run."""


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
                connection.execute("BEGIN IMMEDIATE")
            yield connection

    def backup(self, target: Path) -> None:
        """Copy the live database, including committed changes still in the WAL, and check the copy."""
        with self.connect() as connection, closing(sqlite3.connect(target)) as copy:
            connection.backup(copy)
            result = copy.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(f"integrity check failed: {result}")

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("DROP INDEX IF EXISTS active_run")  # Old site-wide rule: one run at a time.
            connection.executescript(SCHEMA)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(alerts)")}
            if "delivered" not in columns:  # Databases created before delivery was tracked.
                connection.execute("ALTER TABLE alerts ADD COLUMN delivered INTEGER NOT NULL DEFAULT 0")
        # One transaction: a failure part way must not leave the new column without the visitor reassignment, or the
        # next start would skip the migration and show visitors' campaigns in the default workspace.
        with self.connect(write=True) as connection:
            self._migrate_workspaces(connection)
        for run in self.runs():
            if run.status in ("queued", "running"):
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
            "INSERT OR IGNORE INTO workspaces VALUES (?, 'My workspace', ?)", (DEFAULT_WORKSPACE, now()),
        )

    # ---- Workspaces ------------------------------------------------------------------------

    def workspaces(self) -> list[Workspace]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT workspaces.id, name, workspaces.created_at, COUNT(campaigns.id) FROM workspaces
                   LEFT JOIN campaigns ON campaigns.workspace_id=workspaces.id
                   GROUP BY workspaces.id ORDER BY workspaces.id != ?, workspaces.created_at, name""",
                (DEFAULT_WORKSPACE,),
            ).fetchall()
        return [Workspace(id=row[0], name=row[1], created_at=row[2], campaigns=row[3],
                          deletable=row[0] != DEFAULT_WORKSPACE) for row in rows]

    def has_workspace(self, workspace_id: str) -> bool:
        with self.connect() as connection:
            return connection.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is not None

    def workspace(self, workspace_id: str) -> Workspace | None:
        return next((item for item in self.workspaces() if item.id == workspace_id), None)

    def create_workspace(self, name: str, limit: int) -> Workspace | None:
        """A new workspace, or None when there are already `limit` of them. Counted and inserted atomically."""
        workspace = Workspace(id=str(uuid4()), name=name, created_at=now(), campaigns=0)
        with self.connect(write=True) as connection:
            if connection.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0] >= limit:
                return None
            connection.execute("INSERT INTO workspaces VALUES (?, ?, ?)", (workspace.id, name, workspace.created_at))
        return workspace

    def rename_workspace(self, workspace_id: str, name: str) -> bool:
        with self.connect(write=True) as connection:
            return connection.execute("UPDATE workspaces SET name=? WHERE id=?", (name, workspace_id)).rowcount > 0

    def delete_workspace(self, workspace_id: str) -> bool:
        """Delete a workspace with its campaigns (and everything under them) and generated profiles."""
        with self.connect(write=True) as connection:
            if connection.execute(
                "SELECT 1 FROM runs JOIN campaigns ON campaigns.id=runs.campaign_id "
                "WHERE campaigns.workspace_id=? AND runs.status IN ('queued', 'running')", (workspace_id,),
            ).fetchone():
                raise WorkspaceBusy(workspace_id)
            connection.execute("DELETE FROM campaigns WHERE workspace_id=?", (workspace_id,))
            connection.execute("DELETE FROM seller_profiles WHERE workspace_id=?", (workspace_id,))
            return connection.execute("DELETE FROM workspaces WHERE id=?", (workspace_id,)).rowcount > 0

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

    @staticmethod
    def remove_usage(connection: sqlite3.Connection, day: str, key: str) -> None:
        connection.execute("UPDATE usage SET count=MAX(count-1, 0) WHERE day=? AND visitor=?", (day, key))

    @staticmethod
    def delete_visitor_data(connection: sqlite3.Connection, created_before: str, usage_before: str) -> int:
        """Public mode: visitor campaigns and unused generated profiles older than the cutoff, and old usage rows.
        Campaigns with a queued or running run are kept until it ends. Returns the number of campaigns deleted."""
        deleted = connection.execute(
            "DELETE FROM campaigns WHERE json_extract(payload, '$.is_sample')=0 AND created_at < ? "
            "AND id NOT IN (SELECT campaign_id FROM runs WHERE status IN ('queued', 'running'))",
            (created_before,),
        ).rowcount
        connection.execute("DELETE FROM usage WHERE day < ?", (usage_before,))
        connection.execute(
            "DELETE FROM seller_profiles WHERE created_at < ? "
            "AND id NOT IN (SELECT json_extract(payload, '$.seller_profile') FROM campaigns)",
            (created_before,),
        )
        return deleted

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
               limit: int = 200) -> list[Alert]:
        clauses, values = [], []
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
            """INSERT INTO runs VALUES (?, ?, ?, ?, ?)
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
