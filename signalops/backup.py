"""Copy the live database safely: `python -m signalops.backup [folder] [--keep 7]`."""

import argparse
import os
import re
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from .store import Store

ROOT = Path(__file__).resolve().parents[1]
OURS = re.compile(r"^signalops-\d{8}-\d{6}-\d{6}\.sqlite3$")  # Only files this module named are ever pruned.


def create(store: Store, folder: Path, keep: int) -> Path:
    """Write one checked backup, then delete the oldest beyond `keep`. A failed backup deletes nothing older."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"signalops-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}.sqlite3"
    partial = target.with_suffix(".partial")
    try:
        store.backup(partial)
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)
    made = sorted(item for item in folder.iterdir() if OURS.match(item.name))
    for old in made[:-keep]:
        old.unlink()
    return target


def main(arguments: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    database = Path(os.environ.get("SIGNALOPS_DB") or ROOT / "data" / "signalops.sqlite3")
    parser = argparse.ArgumentParser(prog="python -m signalops.backup", description="Back up the SignalOps database.")
    parser.add_argument("folder", nargs="?", type=Path, default=database.parent / "backups")
    parser.add_argument("--keep", type=int, default=7, help="how many backups to keep (default 7)")
    options = parser.parse_args(arguments)
    if options.keep < 1:
        parser.error("--keep must be at least 1")
    if not database.is_file():
        print(f"No database at {database}.", file=sys.stderr)
        return 1
    try:
        target = create(Store(database), options.folder, options.keep)
    except (OSError, sqlite3.Error) as exc:
        print(f"Backup failed: {exc}", file=sys.stderr)
        return 1
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
