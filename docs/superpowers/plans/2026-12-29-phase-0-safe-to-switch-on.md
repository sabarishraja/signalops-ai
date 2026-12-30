# Phase 0: Safe to switch on. Implementation Plan

> **For agentic workers:** built with superpowers:dispatching-parallel-agents, one builder per task in its own worktree. Steps use checkbox (`- [ ]`) syntax.

**Goal:** a staging copy that backs itself up elsewhere every night, says when something is wrong, and is the only way to live.

**Architecture:** the app gains three small modules (`offsite.py`, `health.py`, `alerts.py`) and numbered migrations in `store.py`. One release script deploys staging and promotes that same image to live; GitHub Actions only calls the script.

**Tech Stack:** Python 3.11, FastAPI, SQLite, httpx, cryptography (all present). No new packages.

**Spec:** `docs/superpowers/specs/2026-12-29-enterprise-plan.md`, sections 5, 6 and 9. Approved by the owner on 2026-12-29.

## Global Constraints

- SQL only in `store.py`. No new dependencies. Tests call no outside service: use `httpx.MockTransport` or a fake.
- Never print, log or commit a secret. Errors in logs name the exception type, not its text.
- Backups: daily, encrypted before they leave the machine, kept 30 days. Restore drills use staging data only.
- Data written by this release must stay readable by the previous one.
- Alerts: down 10 minutes, backup missed, 80% of daily runs, email failing. No customer text in any of them.
- Staging: own Fly app `signalops-staging`, own volume, own keys, never customer data.
- A person promotes to live. Nothing deploys live on its own.

## Review Focus

- A backup that uploads but cannot be decrypted (wrong or rotated key): restore must refuse and leave the target untouched. (Task 1)
- A database from a newer release opened by an older one after a rollback: start if safe, otherwise say so plainly. (Task 1)
- A condition that stays broken for days: one alert, one reminder a day, and one message when it clears. (Task 2)
- A readiness check during a long write: it must answer within 2 seconds, not hang. (Task 2)
- Promoting when staging is unhealthy, or running another commit than the one tested: refuse. (Task 3)

---

### Task 0: Shared state (done before the split)

**Files:** `signalops/store.py`, `tests/test_state.py`

**Produces:** `Store.state(key: str) -> str | None`, `Store.set_state(key: str, value: str) -> None`, table `service_state(key TEXT PRIMARY KEY, value TEXT NOT NULL)`.

### Task 1: Numbered migrations and off-site backups

**Files:** modify `signalops/store.py` (`initialize`, `_migrate_workspaces`); create `signalops/offsite.py`, `tests/test_migrations.py`, `tests/test_offsite.py`, `docs/backups.md`

**Consumes:** Task 0; `Store.backup(target)`; `backup.create`.
**Produces:** `offsite.tick(store: Store) -> None` (never raises; does nothing unless configured; at most one successful upload a day, one attempt an hour); `offsite.configured() -> bool`; state key `offsite.last_success` (ISO time, UTC).

- [ ] Tests for migrations: `PRAGMA user_version` ends at `store.SCHEMA_VERSION`; a database from before numbering (version 0, with and without the later columns) upgrades with its rows unchanged; a second start changes nothing; a step that fails leaves version and data as they were; a version above ours opens when `service_state["schema.oldest_reader"]` is at most ours, and otherwise raises `RuntimeError` naming both versions.
- [ ] Implement `MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]]`, one transaction a step. Today's `ALTER TABLE` steps become version 1.
- [ ] Tests for off-site copies against a fake S3 (`httpx.MockTransport`): the stored bytes do not contain the SQLite header; push then restore gives an equal database; a wrong key or a cut file refuses and leaves the target as it was; restoring over an existing file refuses; copies older than 30 days are deleted, but never the newest, and never an object this module did not name; the request signature matches AWS's published SigV4 example.
- [ ] Implement with the names Fly's storage sets: `BUCKET_NAME`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, plus `SIGNALOPS_BACKUP_KEY` (Fernet). Some but not all set is a clear error in the command line and a logged one in `tick`.
- [ ] Command line: `python -m signalops.offsite push | list | restore <name|latest> <target> | drill`. `drill` restores the latest copy to a temporary file, checks integrity, prints row counts and age, and deletes it.

### Task 2: Health, alerts and an outside watcher

**Files:** create `signalops/health.py`, `signalops/alerts.py`, `tests/test_health.py`, `tests/test_alerts.py`, `.github/workflows/uptime.yml`; modify `signalops/main.py`, `signalops/check.py`, `signalops/mailer.py`

**Consumes:** Task 0; state key `offsite.last_success`; the variables of Task 1 to know whether backups are on.
**Produces:** `GET /api/ready`; `alerts.tick(store, people, daily_limit) -> None` (never raises).

- [ ] `/api/health` stays as it is (Fly restarts on it). `/api/ready` answers 200 or 503 with only `{"status", "database", "disk", "scheduler"}`, each `"ok"` or `"failing"`. Database: a read and a rolled-back write within 2 seconds. Disk: 100 MB free. Scheduler: its loop ran within five ticks (at least 5 minutes). Same host-check exemption as health.
- [ ] Alerts: no off-site success for 26 hours while configured; 80% of `daily_limit` used today; 3 emails in a row failed; disk below 100 MB. Sent to `SIGNALOPS_ALERT_WEBHOOK` (Slack's `{"text"}` body) and, unless email is what fails, to `SIGNALOPS_OWNER_EMAIL`. One message when it starts, one a day while it lasts, one when it clears.
- [ ] `uptime.yml`: every 5 minutes, and by hand. Checks staging `/api/ready` and live `/api/health` with retries over about 2 minutes, and fails the job if either is down, so GitHub emails the owner.

### Task 3: Staging and releases

**Files:** create `fly.staging.toml`, `tools/release.py`, `tests/test_release.py`, `.github/workflows/promote.yml`; modify `.github/workflows/deploy.yml`, `docs/going-live.md`, `README.md` (deploy section)

**Produces:** `python tools/release.py staging`; `python tools/release.py live --config fly.toml|fly.service.toml`; `python tools/release.py status`.

- [ ] `staging` refuses uncommitted changes, deploys with `--config fly.staging.toml`, labels the image with the commit, then waits for `/api/ready`.
- [ ] `live` refuses unless staging is ready and runs the commit on `main`; wakes live, runs `python -m signalops.backup` there and downloads the copy to `data/backups/`; deploys staging's exact image; waits for health; prints the rollback command. `--config` has no default.
- [ ] Every outside command goes through one injectable `run`, so tests assert the exact order and that a failed step stops the rest.
- [ ] `deploy.yml` deploys staging only, after CI on main, with `FLY_STAGING_TOKEN`. `promote.yml` runs by hand only, in the `live` environment, with `FLY_LIVE_TOKEN`. Neither secret present: say so and stop.
- [ ] Staging runs public mode, always on (nightly work needs it), until an email provider exists: company mode cannot start without one.

### Task 4: Landing page (main session)

**Files:** `web/home.html`, `web/home.css`, `web/home.js`, `web/threads.js`, `web/story.js`, `tests/test_browser_home.py`; spec `docs/superpowers/specs/2026-12-29-landing-motion-design.md`

### Task 5: Join up, prove and release (main session)

- [ ] Merge the branches, call `offsite.tick` and `alerts.tick` from the server, run every check, independent review.
- [ ] Create staging and its storage, deploy, then the exit test: restore staging from its own copy, and stop staging and time the alert.
