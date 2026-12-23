import sqlite3

import pytest

from signalops import backup
from signalops.models import CampaignInput
from signalops.store import Store


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "live.sqlite3")
    result.initialize()
    result.create_campaign(CampaignInput(name="Kept"))
    return result


def test_backup_is_a_usable_copy_of_a_live_database(store, tmp_path):
    with store.connect() as reader:  # The app is still running.
        reader.execute("SELECT 1")
        target = backup.create(store, tmp_path / "backups", keep=3)
    assert [item.name for item in Store(target).campaigns()] == ["Kept"]


def test_old_backups_are_pruned_and_other_files_kept(store, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    mine = [folder / "notes.txt", folder / "signalops-before-upgrade.sqlite3"]
    for item in mine:
        item.write_text("keep")
    made = [backup.create(store, folder, keep=2) for _ in range(4)]
    assert len(set(made)) == 4
    assert [item.exists() for item in made] == [False, False, True, True]
    assert all(item.exists() for item in mine)


def test_failed_check_leaves_no_backup_and_prunes_nothing(store, tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    first = backup.create(store, folder, keep=1)

    def broken(self, target):
        sqlite3.connect(target).close()
        raise sqlite3.DatabaseError("integrity check failed")

    monkeypatch.setattr(Store, "backup", broken)
    with pytest.raises(sqlite3.DatabaseError):
        backup.create(store, folder, keep=1)
    assert list(folder.iterdir()) == [first]


def test_command_reports_a_missing_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "none.sqlite3"))
    assert backup.main([str(tmp_path / "out")]) == 1
    assert "No database" in capsys.readouterr().err
    assert not (tmp_path / "none.sqlite3").exists()
