"""Numbered schema versions: old databases upgrade unchanged, and a newer one opens only when that is safe."""

import json
import sqlite3
from contextlib import closing

import pytest

from signalops import store as module
from signalops.models import CampaignInput
from signalops.store import SCHEMA_VERSION, Store

LATER = {"alerts": ["delivered"], "workspaces": ["live_limit", "company_id", "keep_days", "retention_at"],
         "runs": ["charged_on", "place"], "campaigns": ["workspace_id"], "seller_profiles": ["workspace_id"]}


def sql(path, *statements):
    with closing(sqlite3.connect(path)) as connection, connection:
        for statement in statements:
            connection.execute(statement)


def dump(path):
    with closing(sqlite3.connect(path)) as connection:
        return [connection.execute("PRAGMA user_version").fetchone()[0], *connection.iterdump()]


def version(path):
    return dump(path)[0]


def rows(path):
    """Every row by column name, without what numbering itself adds."""
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name != 'service_state'")]
        return {table: [dict(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")] for table in tables}


def before_numbering(path, early):
    """A database with a row in the tables that changed. `early` also takes away the columns that came later."""
    store = Store(path)
    store.initialize()
    campaign = store.create_campaign(CampaignInput(name="Kept"))
    run = {"id": "r1", "campaign_id": campaign.id, "status": "completed", "started_at": campaign.created_at, "finished_at": campaign.created_at}
    with store.connect(write=True) as connection:
        connection.execute("INSERT INTO runs(id, campaign_id, started_at, status, payload) VALUES ('r1', ?, ?, 'completed', ?)",
                           (campaign.id, campaign.created_at, json.dumps(run)))
        connection.execute("INSERT INTO alerts(id, campaign_id, created_at, payload) VALUES ('a1', ?, '2026-12-01', '{}')", (campaign.id,))
        connection.execute("INSERT INTO seller_profiles(id, created_at, payload) VALUES ('p1', '2026-12-01', '{}')")
    sql(path, "DROP TABLE service_state", "PRAGMA user_version=0")
    if early:
        sql(path, "DROP INDEX workspaces_by_company", "DROP INDEX campaigns_by_workspace", "DROP INDEX seller_profiles_by_workspace",
            *(f"ALTER TABLE {table} DROP COLUMN {column}" for table, columns in LATER.items() for column in columns))
    return path


def test_a_new_database_has_the_latest_version(tmp_path):
    store = Store(tmp_path / "new.sqlite3")
    store.initialize()
    assert version(store.path) == SCHEMA_VERSION == module.MIGRATIONS[-1][0]
    assert store.state("schema.oldest_reader") == "0"  # The release from before numbering can use it.


def test_a_version_1_database_gains_the_service_tables_and_keeps_its_rows(tmp_path, monkeypatch):
    path = tmp_path / "live.sqlite3"
    with monkeypatch.context() as patch:  # The release that is live before this one.
        patch.setattr(module, "MIGRATIONS", module.MIGRATIONS[:1])
        patch.setattr(module, "SCHEMA_VERSION", 1)
        Store(path).initialize()
        Store(path).create_campaign(CampaignInput(name="Kept"))
        before = rows(path)
        assert version(path) == 1 and "spending" not in before
    Store(path).initialize()
    after = rows(path)
    assert version(path) == SCHEMA_VERSION and {table: after[table] for table in before} == before
    with monkeypatch.context() as patch:  # And back again.
        patch.setattr(module, "MIGRATIONS", module.MIGRATIONS[:1])
        patch.setattr(module, "SCHEMA_VERSION", 1)
        Store(path).initialize()
        assert [item.name for item in Store(path).campaigns()] == ["Kept"]


@pytest.mark.parametrize("early", [False, True])
def test_a_database_from_before_numbering_keeps_its_rows(tmp_path, early):
    path = before_numbering(tmp_path / "old.sqlite3", early)
    before = rows(path)
    assert before["runs"] and before["alerts"] and before["campaigns"] and before["seller_profiles"] and before["workspaces"]
    Store(path).initialize()
    after = rows(path)
    assert version(path) == SCHEMA_VERSION
    for table, kept in before.items():
        assert [{name: new[name] for name in old} for old, new in zip(kept, after[table], strict=True)] == kept
    for table, columns in LATER.items():
        assert set(columns) <= set(after[table][0])
    upgraded = Store(path)
    assert [item.name for item in upgraded.campaigns("default")] == ["Kept"]
    assert [item.id for item in upgraded.runs()] == ["r1"]


def test_a_second_start_changes_nothing(tmp_path):
    path = before_numbering(tmp_path / "old.sqlite3", early=True)
    Store(path).initialize()
    first = dump(path)
    Store(path).initialize()
    assert dump(path) == first


def numbered(monkeypatch, *steps):
    monkeypatch.setattr(module, "MIGRATIONS", [*module.MIGRATIONS, *steps])
    monkeypatch.setattr(module, "SCHEMA_VERSION", steps[-1][0])


def test_steps_run_once_and_in_order(tmp_path, monkeypatch):
    store = Store(tmp_path / "live.sqlite3")
    store.initialize()
    ran = []
    first, second = SCHEMA_VERSION + 1, SCHEMA_VERSION + 2
    numbered(monkeypatch, (first, lambda connection: ran.append(first)), (second, lambda connection: ran.append(second)))
    store.initialize()
    store.initialize()
    assert ran == [first, second] and version(store.path) == second


def test_a_failed_step_leaves_version_and_data_as_they_were(tmp_path, monkeypatch):
    path = before_numbering(tmp_path / "old.sqlite3", early=False)
    Store(path).initialize()
    before = dump(path)

    def broken(connection):
        connection.execute("ALTER TABLE campaigns ADD COLUMN extra TEXT")
        connection.execute("DELETE FROM alerts")
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as patch:
        numbered(patch, (SCHEMA_VERSION + 1, broken))
        with pytest.raises(sqlite3.OperationalError):
            Store(path).initialize()
    assert dump(path) == before
    Store(path).initialize()


def test_a_failure_in_the_first_step_leaves_an_old_database_untouched(tmp_path, monkeypatch):
    path = before_numbering(tmp_path / "old.sqlite3", early=True)
    before = dump(path)

    def broken(connection):
        raise RuntimeError("disk full")

    monkeypatch.setattr(Store, "_migrate_workspaces", staticmethod(broken))
    with pytest.raises(RuntimeError):
        Store(path).initialize()
    assert dump(path) == before


def test_a_newer_database_opens_when_it_says_we_can_use_it(tmp_path):
    store = Store(tmp_path / "newer.sqlite3")
    store.initialize()
    store.create_campaign(CampaignInput(name="Kept"))
    store.set_state("schema.oldest_reader", str(SCHEMA_VERSION))
    sql(store.path, "DROP INDEX campaigns_by_workspace", f"PRAGMA user_version={SCHEMA_VERSION + 4}")
    before = dump(store.path)
    store.initialize()
    assert dump(store.path) == before  # Its own version stays, and we do not bring back what it dropped.
    assert [item.name for item in store.campaigns()] == ["Kept"]


@pytest.mark.parametrize("statement", [
    f"UPDATE service_state SET value='{SCHEMA_VERSION + 1}' WHERE key='schema.oldest_reader'", "UPDATE service_state SET value='soon'",
    "DELETE FROM service_state", "DROP TABLE service_state",
])
def test_a_newer_database_is_refused_otherwise(tmp_path, statement):
    store = Store(tmp_path / "newer.sqlite3")
    store.initialize()
    sql(store.path, statement, f"PRAGMA user_version={SCHEMA_VERSION + 4}")
    before = dump(store.path)
    with pytest.raises(RuntimeError) as raised:
        store.initialize()
    assert f"version {SCHEMA_VERSION + 4}," in str(raised.value) and f"version {SCHEMA_VERSION}." in str(raised.value)
    assert dump(store.path) == before
