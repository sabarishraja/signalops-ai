"""Put a commit on staging, then promote that exact image to live. People and GitHub Actions both use this script.

    python tools/release.py staging                           # build this commit and deploy it to staging
    python tools/release.py live --config fly.toml            # staging's image to live, as the public demo
    python tools/release.py live --config fly.service.toml    # staging's image to live, as the service for companies
    python tools/release.py status                            # what runs where; changes nothing

It needs git and a signed-in flyctl (or FLY_API_TOKEN), and only the standard library, so a workflow that holds a token
installs no packages. Steps run in order and the first failure stops the rest.
"""

import argparse
import http.client
import json
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STAGING, LIVE = "signalops-staging", "signalops"
STAGING_CONFIG = "fly.staging.toml"
LIVE_CONFIGS = {"fly.toml": "the public demo", "fly.service.toml": "the service for companies"}
STAGING_URL = "https://signalops-staging.fly.dev/api/ready"
LIVE_URL = "https://signalops.sabarishraja.com/api/health"
ATTEMPTS, PAUSE = 36, 5  # About 3 minutes, more when requests hang.
BACKUP = re.compile(r"^/data/backups/(signalops-\d{8}-\d{6}-\d{6}\.sqlite3)\s*$", re.MULTILINE)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")

Run = Callable[..., "subprocess.CompletedProcess[str]"]
Get = Callable[[str], tuple[int, str]]


class Stop(Exception):
    """A step failed or a check refused, so nothing after it may run."""


def run(command: list[str], show: bool = False) -> "subprocess.CompletedProcess[str]":
    """Run one program without a shell. `show` streams its output, for long steps; no program may wait for an answer."""
    try:
        return subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=not show, text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        raise Stop(f"Could not start {command[0]}: {exc.strerror}. Is it installed and on the PATH?") from exc


def get(url: str) -> tuple[int, str]:
    """Status and body, or status 0 when there was no answer."""
    try:
        with urllib.request.urlopen(url, timeout=10) as answer:
            return answer.status, answer.read(10_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code, ""
    except (OSError, http.client.HTTPException):
        return 0, ""


def ok(answer: tuple[int, str]) -> bool:
    """A 200 that says "ok" itself, so a proxy's or another app's page does not pass."""
    try:
        body = json.loads(answer[1])
    except ValueError:
        return False
    return answer[0] == 200 and isinstance(body, dict) and body.get("status") == "ok"


def mode(machine: dict[str, Any]) -> str | None:
    """Which configuration a live machine was deployed with, or None when its settings match neither."""
    env = machine.get("config", {}).get("env", {})
    if env.get("SIGNALOPS_PUBLIC") == "1":
        return "fly.toml"
    return "fly.service.toml" if env.get("SIGNALOPS_SIGNUPS") == "company" else None


def image(machine: dict[str, Any]) -> str:
    """The exact image, by digest: a tag can be moved to another one."""
    ref = machine["image_ref"]
    return f"{ref['registry']}/{ref['repository']}@{ref['digest']}"


def check_copy(path: Path) -> None:
    """Refuse a backup that did not arrive whole. `fly ssh sftp` succeeding is not proof."""
    if not path.is_file() or not path.stat().st_size:
        raise Stop("The backup did not arrive: the downloaded file is missing or empty.")
    try:
        # immutable: read the file alone and leave no -wal or -shm files beside it.
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)) as db:
            sound = db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            tables = db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    except sqlite3.Error as exc:
        raise Stop(f"The downloaded backup is damaged: {exc}") from exc
    if not sound or not tables:
        raise Stop("The downloaded backup is damaged or has no tables.")


class Release:
    """The steps. Every outside command goes through `run` and every request through `get`, so tests can replace both."""

    def __init__(self, run: Run = run, get: Get = get, sleep: Callable[[float], None] = time.sleep, backups: Path = ROOT / "data" / "backups"):
        self.run, self.get, self.sleep, self.backups = run, get, sleep, backups

    def must(self, command: list[str], show: bool = False) -> str:
        done = self.run(command, show=show)
        if done.returncode:
            said = ((done.stderr or "") + (done.stdout or "")).strip()[-2000:]
            raise Stop(f"`{' '.join(command)}` failed with exit code {done.returncode}." + (f"\n{said}" if said else ""))
        return done.stdout or ""

    def wait(self, name: str, url: str) -> None:
        for attempt in range(ATTEMPTS):
            if attempt:
                self.sleep(PAUSE)
            answer = self.get(url)
            if ok(answer):
                return
        raise Stop(f"{name} is not ready: {url} last answered {answer[0] or 'nothing'}.")

    def machine(self, app: str) -> dict[str, Any]:
        """The app's machine. Several machines are fine only when all run one image; SQLite needs exactly one anyway."""
        try:
            machines = json.loads(self.must(["flyctl", "status", "--app", app, "--json"])).get("Machines") or []
            images = {image(machine) for machine in machines}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise Stop(f"Could not understand what flyctl says about {app} ({type(exc).__name__}).") from exc
        if len(images) != 1 or not DIGEST.fullmatch(images.pop().partition("@")[2]):
            raise Stop(f"{app} does not run exactly one known image.")
        return machines[0]

    def committed(self) -> str:
        if self.must(["git", "status", "--porcelain"]).strip():
            raise Stop("There are uncommitted changes or untracked files. Commit or remove them, so that the release is a commit.")
        return self.must(["git", "rev-parse", "HEAD"]).strip()

    def staging(self) -> None:
        commit = self.committed()
        print(f"Deploying {commit} to staging.", flush=True)
        self.must(["flyctl", "deploy", "--config", STAGING_CONFIG, "--app", STAGING, "--remote-only", "--ha=false", "--image-label", commit], show=True)
        self.wait("Staging", STAGING_URL)
        if self.machine(STAGING)["image_ref"].get("tag") != commit:
            raise Stop("Staging answers, but it does not run the commit just deployed.")
        print(f"Staging is ready on {commit}.")

    def live(self, config: str) -> None:
        commit = self.committed()
        self.must(["git", "fetch", "--quiet", "origin", "main"])
        if commit != self.must(["git", "rev-parse", "origin/main"]).strip():
            raise Stop("This checkout is not the latest commit on main. Live gets that commit's configuration, so switch to it first.")
        tested = self.machine(STAGING)
        if tested["image_ref"].get("tag") != commit:
            raise Stop(f"Staging does not run {commit}, the latest commit on main. Deploy it there first.")
        if not ok(self.get(STAGING_URL)):
            raise Stop("Staging is not ready, so its image is not promoted.")
        before = self.machine(LIVE)
        was = mode(before)
        print(f"Live is {LIVE_CONFIGS[was] if was else 'in a mode this script does not know'}. It will be {LIVE_CONFIGS[config]}, on {commit}.", flush=True)
        self.wait("Live", LIVE_URL)  # The demo sleeps when idle, and a stopped machine cannot be backed up.
        copy = self.back_up()
        print(f"Backed up live to {copy}.", flush=True)
        try:
            self.must(["flyctl", "deploy", "--config", config, "--app", LIVE, "--ha=false", "--image", image(tested)], show=True)
            self.wait("Live", LIVE_URL)
            if self.machine(LIVE)["image_ref"]["digest"] != tested["image_ref"]["digest"]:
                raise Stop("Live answers, but it does not run the image just deployed.")
            print(f"Live is healthy on {commit}.")
        finally:  # Needed most when the deploy failed.
            print("To go back to the image and mode live had before (this does not restore the database):\n"
                  f"  flyctl deploy --config {was or '<fly.toml or fly.service.toml>'} --app {LIVE} --ha=false --image {image(before)}", flush=True)

    def back_up(self) -> Path:
        """Copy live's database there, then bring the copy here and check it."""
        found = BACKUP.findall(self.must(["flyctl", "ssh", "console", "--app", LIVE, "-C", "python -m signalops.backup"]))
        if not found:
            raise Stop("The backup on live did not name a file, so nothing is deployed.")
        self.backups.mkdir(parents=True, exist_ok=True)
        copy = self.backups / f"live-{found[-1]}"  # The prefix keeps `python -m signalops.backup` here from pruning it.
        if copy.exists():
            raise Stop(f"The backup {copy} already exists.")
        try:
            self.must(["flyctl", "ssh", "sftp", "get", f"/data/backups/{found[-1]}", str(copy), "--app", LIVE])
            check_copy(copy)
        except BaseException:
            copy.unlink(missing_ok=True)  # Never leave a bad copy that looks like a good one.
            raise
        return copy

    def status(self) -> None:
        problems = []
        for app in (STAGING, LIVE):
            try:
                machine = self.machine(app)
            except Stop as exc:
                problems.append(str(exc))
                continue
            print(f"{app}: {machine.get('state')}, {mode(machine) or 'unknown mode'}\n  image {image(machine)}\n  label {machine['image_ref'].get('tag') or 'none'}")
            if app == STAGING:  # Asking live would wake it.
                print(f"  ready: {'yes' if ok(self.get(STAGING_URL)) else 'no'}")
        if problems:
            raise Stop("\n".join(problems))


def main(arguments: list[str] | None = None, release: Release | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python tools/release.py", description="Deploy to staging, and promote staging's image to live.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("staging", help="deploy this commit to staging")
    live = commands.add_parser("live", help="promote staging's image to live")
    live.add_argument("--config", required=True, choices=list(LIVE_CONFIGS), help="what live becomes: fly.toml is the public demo, fly.service.toml the service for companies")
    commands.add_parser("status", help="show what runs where")
    options = parser.parse_args(arguments)
    release = release or Release()
    try:
        if options.command == "live":
            release.live(options.config)
        else:
            getattr(release, options.command)()
    except Stop as exc:
        print(f"Stopped. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]  # flyctl's words may not fit this console.
    sys.stderr.reconfigure(errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
