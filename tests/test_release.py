"""The release script, with a fake flyctl, git and web. Nothing here reaches Fly."""

import json
import sqlite3
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

from tools import release

ROOT = Path(__file__).resolve().parents[1]
COMMIT, OTHER = "a" * 40, "b" * 40
NEW, OLD = "sha256:" + "1" * 64, "sha256:" + "2" * 64
REMOTE = "/data/backups/signalops-20261230-005959-232971.sqlite3"
STAGING_IMAGE = f"registry.fly.io/signalops-staging@{NEW}"
READY = json.dumps({"status": "ok", "database": "ok", "disk": "ok", "scheduler": "ok"})


def database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE campaigns(id TEXT)")
        db.executemany("INSERT INTO campaigns VALUES (?)", [("x" * 500,)] * 200)


class World:
    """Answers like git, flyctl (shapes taken from 0.5.38) and the two sites, and keeps the order they were asked in."""

    def __init__(self, folder: Path):
        self.folder, self.events, self.commands = folder, [], []
        self.fails: str | None = None
        self.changes, self.head, self.main = "", COMMIT, COMMIT
        self.apps = {
            "signalops-staging": self.machine("signalops-staging", COMMIT, NEW, {"SIGNALOPS_PUBLIC": "1"}),
            "signalops": self.machine("signalops", "deployment-01MB27", OLD, {"SIGNALOPS_PUBLIC": "1"}),
        }
        self.answers: dict[str, list[tuple[int, str]]] = {"staging": [(200, READY)], "live": [(200, '{"status":"ok"}')]}
        self.backup_output = f"Connecting to fdaa:150:50c9::2... complete\r\n{REMOTE}\r\n"
        self.download = database

    @staticmethod
    def machine(repository: str, tag: str, digest: str, env: dict[str, str]) -> list[dict]:
        image = {"registry": "registry.fly.io", "repository": repository, "tag": tag, "digest": digest}
        return [{"id": "m1", "state": "started", "image_ref": image, "config": {"env": env}}]

    def run(self, command: list[str], show: bool = False) -> subprocess.CompletedProcess[str]:
        assert all(isinstance(part, str) for part in command)
        app = command[command.index("--app") + 1] if "--app" in command else ""
        words = {"status": "status", "deploy": "deploy", "console": "backup", "sftp": "download"}
        name = command[1] if command[0] == "git" else words[command[2] if command[1] == "ssh" else command[1]]
        name = f"git {name}" if command[0] == "git" else f"{name} {app}"
        self.events.append(name)
        self.commands.append(command)
        if name == self.fails:
            return subprocess.CompletedProcess(command, 1, "", "it broke")
        return subprocess.CompletedProcess(command, 0, self.output(name, command), "")

    def output(self, name: str, command: list[str]) -> str:
        if name == "git status":
            return self.changes
        if name == "git rev-parse":
            return {"HEAD": self.head, "origin/main": self.main}[command[-1]] + "\n"
        if name.startswith("status"):
            return json.dumps({"ID": command[-1], "Machines": self.apps[name.split()[1]]})
        if name == "deploy signalops":
            self.apps["signalops"] = self.machine("signalops-staging", "", command[command.index("--image") + 1].split("@")[1], {})
        if name.startswith("backup"):
            return self.backup_output
        if name.startswith("download") and self.download:
            self.download(Path(command[5]))
        return ""

    def get(self, url: str) -> tuple[int, str]:
        site = {release.STAGING_URL: "staging", release.LIVE_URL: "live"}[url]
        self.events.append(f"get {site}")
        answers = self.answers[site]
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def main_with(self, *arguments: str) -> int:
        return release.main(list(arguments), release.Release(self.run, self.get, lambda seconds: None, self.folder))

    def deploys(self) -> list[list[str]]:
        return [command for command in self.commands if command[1] == "deploy"]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "backups")


LIVE_STEPS = ["git status", "git rev-parse", "git fetch", "git rev-parse", "status signalops-staging", "get staging",
              "status signalops", "get live", "backup signalops", "download signalops", "deploy signalops", "get live",
              "status signalops"]


def test_staging_steps_in_order(world, capsys):
    assert world.main_with("staging") == 0
    assert world.events == ["git status", "git rev-parse", "deploy signalops-staging", "get staging", "status signalops-staging"]
    [deploy] = world.deploys()
    assert deploy == ["flyctl", "deploy", "--config", "fly.staging.toml", "--app", "signalops-staging", "--remote-only",
                      "--ha=false", "--image-label", COMMIT]
    assert COMMIT in capsys.readouterr().out


def test_staging_refuses_uncommitted_changes(world, capsys):
    world.changes = " M signalops/main.py\n?? new.py\n"
    assert world.main_with("staging") == 1
    assert world.events == ["git status"]
    assert "uncommitted" in capsys.readouterr().err


@pytest.mark.parametrize("step", ["git status", "git rev-parse", "deploy signalops-staging", "status signalops-staging"])
def test_a_failed_staging_step_stops_the_rest(world, step, capsys):
    world.fails = step
    assert world.main_with("staging") == 1
    assert world.events[-1] == step and world.events.count(step) == 1
    assert "it broke" in capsys.readouterr().err


def test_staging_waits_until_ready(world):
    world.answers["staging"] = [(0, ""), (503, '{"status":"failing"}'), (200, READY)]
    assert world.main_with("staging") == 0
    assert world.events.count("get staging") == 3


@pytest.mark.parametrize("answer", [(503, '{"status":"failing"}'), (0, ""), (404, "{}"), (200, "<html>"), (200, '{"status":"failing"}'), (200, "[]")])
def test_staging_gives_up_when_it_never_gets_ready(world, answer, capsys):
    world.answers["staging"] = [answer]
    assert world.main_with("staging") == 1
    assert world.events.count("get staging") == release.ATTEMPTS
    assert "not ready" in capsys.readouterr().err


def test_staging_fails_when_the_old_image_still_answers(world):
    world.apps["signalops-staging"] = world.machine("signalops-staging", OTHER, OLD, {})
    assert world.main_with("staging") == 1


@pytest.mark.parametrize("config", ["fly.toml", "fly.service.toml"])
def test_live_steps_in_order(world, config, capsys):
    assert world.main_with("live", "--config", config) == 0
    assert world.events == LIVE_STEPS
    [deploy] = world.deploys()
    assert deploy == ["flyctl", "deploy", "--config", config, "--app", "signalops", "--ha=false", "--image", STAGING_IMAGE]
    [saved] = world.folder.iterdir()
    assert saved.name == "live-signalops-20261230-005959-232971.sqlite3"  # A local `signalops.backup` prunes only signalops-*.
    out = capsys.readouterr().out
    # Going back restores the mode live had, not the one just asked for.
    assert f"flyctl deploy --config fly.toml --app signalops --ha=false --image registry.fly.io/signalops@{OLD}" in out


def test_live_needs_a_stated_mode(world, capsys):
    for arguments in (["live"], ["live", "--config", "fly.staging.toml"], ["live", "--config", "choose"], ["live", "--config", ""]):
        with pytest.raises(SystemExit) as stopped:
            world.main_with(*arguments)
        assert stopped.value.code == 2
    assert world.events == []
    assert "--config" in capsys.readouterr().err


@pytest.mark.parametrize("step", ["git status", "git rev-parse", "git fetch", "status signalops-staging", "status signalops",
                                  "backup signalops", "download signalops", "deploy signalops"])
def test_a_failed_live_step_stops_the_rest(world, step, capsys):
    world.fails = step
    assert world.main_with("live", "--config", "fly.toml") == 1
    assert world.events == LIVE_STEPS[:LIVE_STEPS.index(step) + 1]
    assert "it broke" in capsys.readouterr().err


@pytest.mark.parametrize("change", ["dirty", "behind main", "staging on another commit", "staging not ready", "staging empty",
                                    "staging mixed", "no digest"])
def test_live_refuses_before_touching_live(world, change):
    if change == "dirty":
        world.changes = " M fly.toml\n"
    elif change == "behind main":
        world.main = OTHER
    elif change == "staging on another commit":
        world.apps["signalops-staging"] = world.machine("signalops-staging", OTHER, NEW, {})
    elif change == "staging not ready":
        world.answers["staging"] = [(503, READY)]
    elif change == "staging empty":
        world.apps["signalops-staging"] = []
    elif change == "staging mixed":
        world.apps["signalops-staging"] += world.machine("signalops-staging", OTHER, OLD, {})
    else:
        world.apps["signalops-staging"][0]["image_ref"]["digest"] = ""
    assert world.main_with("live", "--config", "fly.toml") == 1
    assert not [event for event in world.events if event.endswith(("live", " signalops"))]


def test_live_that_never_wakes_is_not_deployed(world):
    world.answers["live"] = [(0, "")]
    assert world.main_with("live", "--config", "fly.toml") == 1
    assert "backup signalops" not in world.events and not world.deploys()


def test_live_is_woken_before_the_backup(world):
    world.answers["live"] = [(0, ""), (502, ""), (200, '{"status":"ok"}')]
    assert world.main_with("live", "--config", "fly.toml") == 0
    assert world.events[7:11] == ["get live", "get live", "get live", "backup signalops"]


def cut(path: Path) -> None:
    database(path)
    path.write_bytes(path.read_bytes()[:20_000])


def scrambled(path: Path) -> None:
    database(path)
    data = bytearray(path.read_bytes())
    data[8192:12288] = b"\xff" * 4096
    path.write_bytes(bytes(data))


@pytest.mark.parametrize("download", [None, Path.touch, lambda path: path.write_text("not a database" * 100), cut, scrambled,
                                      lambda path: sqlite3.connect(path).executescript("PRAGMA user_version=1").connection.close()])
def test_a_missing_or_damaged_backup_stops_the_release(world, download, capsys):
    world.download = download
    assert world.main_with("live", "--config", "fly.toml") == 1
    assert world.events[-1] == "download signalops" and not world.deploys()
    assert not list(world.folder.glob("*"))  # A bad copy must not be mistaken for a good one later.
    assert "backup" in capsys.readouterr().err.lower()


@pytest.mark.parametrize("output", ["", "Connecting to x... complete\n", "Backup failed: disk full", "/data/backups/../../etc/passwd\n"])
def test_a_backup_that_names_no_file_stops_the_release(world, output):
    world.backup_output = output
    assert world.main_with("live", "--config", "fly.toml") == 1
    assert world.events[-1] == "backup signalops"


def test_an_unhealthy_live_fails_and_says_how_to_go_back(world, capsys):
    world.answers["live"] = [(200, '{"status":"ok"}'), (500, "")]
    assert world.main_with("live", "--config", "fly.service.toml") == 1
    assert f"--image registry.fly.io/signalops@{OLD}" in capsys.readouterr().out


def test_live_still_on_the_old_image_fails(world, monkeypatch):
    monkeypatch.setattr(world, "output", lambda name, command, real=world.output: "" if name == "deploy signalops" else real(name, command))
    assert world.main_with("live", "--config", "fly.toml") == 1


def test_going_back_asks_for_the_mode_when_it_cannot_tell(world, capsys):
    world.apps["signalops"] = world.machine("signalops", "deployment-01MB27", OLD, {})
    assert world.main_with("live", "--config", "fly.toml") == 0
    assert "--config <fly.toml or fly.service.toml>" in capsys.readouterr().out


def test_status_only_reads(world, capsys):
    assert world.main_with("status") == 0
    assert world.events == ["status signalops-staging", "get staging", "status signalops"]  # Asking live would wake it.
    out = capsys.readouterr().out
    assert COMMIT in out and "fly.toml" in out


def test_status_shows_live_when_staging_does_not_exist(world, capsys):
    world.fails = "status signalops-staging"
    assert world.main_with("status") == 1
    assert OLD in capsys.readouterr().out


def test_configurations_match_the_script():
    staging = tomllib.loads((ROOT / release.STAGING_CONFIG).read_text(encoding="utf-8"))
    assert staging["app"] == release.STAGING and staging["primary_region"] == "iad"
    assert staging["env"]["SIGNALOPS_PUBLIC"] == "1"
    assert staging["env"]["SIGNALOPS_ALLOWED_HOSTS"] == "signalops-staging.fly.dev,localhost,127.0.0.1"
    assert staging["http_service"]["auto_stop_machines"] == "off" and staging["http_service"]["min_machines_running"] == 1
    assert staging["mounts"] == [{"source": "signalops_staging_data", "destination": "/data"}]
    assert staging["vm"][0]["memory"] == "512mb"
    assert not any("SALT" in name or "KEY" in name for name in staging["env"])
    for config in release.LIVE_CONFIGS:
        live = tomllib.loads((ROOT / config).read_text(encoding="utf-8"))
        assert live["app"] == release.LIVE
        assert release.mode({"config": {"env": live["env"]}}) == config


def test_workflows_only_call_the_script():
    deploy, promote = ((ROOT / ".github/workflows" / name).read_text(encoding="utf-8") for name in ("deploy.yml", "promote.yml"))
    assert "tools/release.py staging" in deploy and "release.py live" not in deploy and "FLY_LIVE_TOKEN" not in deploy
    assert 'tools/release.py live --config "$CONFIG"' in promote and "environment: live" in promote
    assert "workflow_run" not in promote and "push:" not in promote
    # GitHub preselects the first choice, so the first must be one the script refuses.
    first = promote.split("options:")[1].split("- ")[1].splitlines()[0].strip()
    assert first not in release.LIVE_CONFIGS
    for text in (deploy, promote):
        assert "flyctl deploy" not in text and "contents: read" in text
        commands = [line for line in text.splitlines() if "run:" in line or line.startswith(" " * 10)]
        assert not [line for line in commands if "${{" in line and ("run:" in line or "echo" in line)]
