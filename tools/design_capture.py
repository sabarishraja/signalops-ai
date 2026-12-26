"""Capture every SignalOps screen and state for design work.

    python tools/design_capture.py [folder]      (default: artifacts/design-handoff)

Starts temporary servers with their own databases and no provider keys, blocks outside requests, and writes
screenshots, sample data, the current styles and a printed report. Exits 1 if a screen overflows or logs an error.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import httpx
from playwright.sync_api import Page, Route, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from signalops.models import CampaignInput, Run, SellerProfile, now  # noqa: E402
from signalops.store import Store  # noqa: E402

SIZES = {"desktop": (1440, 1000), "mobile": (390, 844)}
Step = Callable[[Page], object]


def click(name: str, role: str = "button") -> Step:
    return lambda page: page.get_by_role(role, name=name, exact=True).first.click()  # type: ignore[arg-type]


def open_draft(testid: str, status: str) -> Step:
    """Open the first queue row with this status. The list is hidden on phones, so its click is sent directly."""
    def step(page: Page) -> None:
        page.locator(".queue-row").filter(has_text=status).last.dispatch_event("click")
        page.get_by_test_id(testid).wait_for()
    return step


@contextmanager
def server(folder: Path, name: str, **extra: str) -> Iterator[tuple[str, Path]]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    database = folder / f"{name}.sqlite3"
    blank = dict.fromkeys(("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY", "HUBSPOT_TOKEN", "HUNTER_API_KEY", "SIGNALOPS_WEBHOOK_URL",
                           "SIGNALOPS_PUBLIC", "SIGNALOPS_SELLER_DIR"), "")
    from cryptography.fernet import Fernet

    env = os.environ | blank | {"SIGNALOPS_DB": str(database), "SIGNALOPS_SECRET_KEY": Fernet.generate_key().decode()} | extra
    with (folder / f"{name}.log").open("w") as log, subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "signalops.main:app", "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=log,
    ) as process:
        url = f"http://127.0.0.1:{port}"
        try:
            for _ in range(150):
                try:
                    if httpx.get(url + "/api/health", timeout=1, trust_env=False).is_success:
                        break
                except httpx.RequestError:
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"The {name} server did not start. See {log.name}.")
            yield url, database
        finally:
            process.terminate()


def seed(url: str, database: Path, out: Path) -> dict[str, str]:
    """Fill the local server with one example of each state, and save sample API data."""
    with httpx.Client(base_url=url, timeout=60, trust_env=False) as api:
        def call(method: str, path: str, **options: object):  # type: ignore[no-untyped-def]
            response = api.request(method, path, **options)  # type: ignore[arg-type]
            response.raise_for_status()
            return response.json() if response.content else None

        sample = next(item for item in call("GET", "/api/campaigns") if item["is_sample"])["id"]
        call("POST", f"/api/campaigns/{sample}/run")  # A second check, so Monitoring has changes to show.
        for _ in range(200):
            if call("GET", "/api/runs")[0]["status"] not in ("queued", "running"):
                break
            time.sleep(0.1)
        call("PUT", f"/api/campaigns/{sample}/watch", json={"interval_hours": 168})
        accounts = call("GET", f"/api/accounts?campaign_id={sample}")
        top = call("GET", f"/api/accounts/{accounts[0]['id']}")
        drafts = {item["channel"]: item for item in top["drafts"]}
        call("POST", f"/api/drafts/{drafts['email']['id']}/approve")
        blocked = drafts["follow_up"]
        call("PATCH", f"/api/drafts/{blocked['id']}", json={"body": blocked["body"] + "\n\nCongrats on closing your Series C!"})
        empty = call("POST", "/api/workspaces", json={"name": "Northwind Traders"})["id"]
        call("POST", "/api/workspaces", json={"name": "Acme Corp, Europe, Middle East and Africa expansion team"})
        samples = {"account": call("GET", f"/api/accounts/{accounts[0]['id']}"), "review-queue": call("GET", "/api/review")[:2],
                   "alerts": call("GET", "/api/alerts")[:4], "campaigns": call("GET", "/api/campaigns"),
                   "latest-run": call("GET", "/api/runs")[0]}
    store = Store(database)
    lumen = json.loads((ROOT / "signalops" / "sellers" / "lumen.json").read_text(encoding="utf-8"))
    store.save_seller_profile(SellerProfile.model_validate(dict(
        lumen, id="site-brightpath-example", name="Brightpath Observability (fictional)", origin="Generated from 3 public pages of example.com")), None)
    failed = store.create_campaign(CampaignInput(name="European fintech platforms", mode="live", objective="Find teams modernizing payment APIs."))
    store.create_campaign(CampaignInput(name="Retail platform teams", mode="demo", objective="See which retailers are changing their platforms."))
    with store.connect(write=True) as connection:
        store.write_run(connection, Run(id="failed-example", campaign_id=failed.id, started_at=now(), finished_at=now(), status="failed"))
    (out / "data").mkdir()
    for name, value in samples.items():
        (out / "data" / f"{name}.json").write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"account": accounts[0]["id"], "weak": accounts[-1]["id"], "campaign": sample, "empty": empty}


def with_model(page: Page) -> None:
    """Show the screens as they look with a model configured, without needing a key."""
    def reply(route: Route) -> None:
        response = route.fetch()
        route.fulfill(response=response, json=response.json() | {"model_configured": True, "model": "example-model"})
    page.route("**/api/settings", reply)


def offline(page: Page) -> None:
    page.route("**/api/accounts", lambda route: route.abort())


def in_workspace(identifier: str) -> Step:
    return lambda page: page.add_init_script(f"document.cookie = 'signalops_workspace={identifier}; path=/'")


BASE: dict[str, str] = {}


def screens(ids: dict[str, str]) -> list[tuple[str, str, str, list[Step], list[Step]]]:
    """(name, server, path, steps before loading, steps after loading)."""
    account = f"/app#account/{ids['account']}"
    studio = f"/app#outreach/{ids['account']}"
    rows: list[tuple[str, str, str, list[Step], list[Step]]] = [
        ("01-front-page", "local", "/", [], []),
        ("02-overview", "local", "/app#overview", [], []),
        ("03-your-company", "local", "/app#company", [with_model], []),
        ("03b-your-company-no-model", "local", "/app#company", [], []),
        ("03c-edit-profile-dialog", "local", "/app#company", [with_model], [click("Edit profile")]),
        ("04-campaigns", "local", "/app#campaigns", [], []),
        ("04b-new-campaign", "local", "/app#campaigns/new", [], []),
        ("04c-watch-dialog", "local", "/app#campaigns", [], [click("Watch")]),
        ("05-accounts", "local", "/app#accounts", [], []),
        ("06-account", "local", account, [], []),
        ("06b-account-weak-evidence", "local", f"/app#account/{ids['weak']}", [], []),
        ("07-buying-signals", "local", "/app#signals", [], []),
        ("08-monitoring", "local", "/app#monitoring", [], []),
        ("09-review-queue", "local", "/app#review", [], []),
        ("09b-review-no-source", "local", "/app#review", [], [open_draft("review-draft", "no source")]),
        ("09c-review-held", "local", "/app#review", [], [open_draft("review-held", "held")]),
        ("09d-no-source-dialog", "local", "/app#review", [], [open_draft("review-draft", "no source"), click("Review and approve")]),
        ("09e-source-dialog", "local", "/app#review", [], [
            lambda page: page.locator('[data-action="show-evidence"]').first.click()]),
        ("10-studio-approved", "local", studio + "?channel=email", [], []),
        ("10b-studio-no-source", "local", studio + "?channel=follow_up", [], []),
        ("10c-studio-ready", "local", studio + "?channel=linkedin", [], []),
        ("10d-studio-edited", "local", studio + "?channel=follow_up", [], [
            lambda page: page.locator("[data-line]").last.fill("Congrats on the launch!")]),
        ("10e-cite-a-source", "local", studio + "?channel=follow_up", [], [click("Cite a source")]),
        ("11-agent-activity", "local", "/app#activity", [], []),
        ("11b-agent-trace-open", "local", "/app#activity", [], [
            lambda page: page.get_by_test_id("agent-step").filter(has_text="Outreach Generation").last.locator("summary").click()]),
        ("12-settings", "local", "/app#settings", [], []),
        ("13-workspaces-dialog", "local", "/app#overview", [], [
            lambda page: page.locator(".client-switch").click()]),
        ("14-export-dialog", "local", "/app#campaigns", [], [
            lambda page: page.locator('#header [data-action="export"]').click()]),
        ("15-client-report", "local", f"/api/campaigns/{ids['campaign']}/report", [], []),
        ("16-server-unreachable", "local", "/app#accounts", [offline], []),
        ("17-public-demo-overview", "public", "/app#overview", [], []),
        ("17b-public-demo-settings", "public", "/app#settings", [], []),
    ]
    for page_name in ("overview", "campaigns", "accounts", "signals", "monitoring", "review", "outreach", "activity"):
        rows.append((f"20-empty-{page_name}", "local", f"/app?empty#{page_name}", [in_workspace(ids["empty"])], []))
    return rows


def only(base: str) -> Callable[[Route], None]:
    return lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort()


def collect(errors: list[str]) -> Callable[[object], None]:
    return lambda error: errors.append(str(error))


def capture(job: tuple[str, list[tuple[str, str, str, list[Step], list[Step]]], Path]) -> list[str]:
    size, rows, out = job
    width, height = SIZES[size]
    problems = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for name, host, path, before, after in rows:
            if size == "mobile" and name == "14-export-dialog":
                continue  # The top bar's Export button is hidden on phones.
            context = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce")
            page = context.new_page()
            page.set_default_timeout(10000)
            errors: list[str] = []
            page.on("pageerror", collect(errors))
            base = BASE[host]
            page.route("**/*", only(base))
            try:
                for step in before:
                    step(page)
                page.goto(base + path)
                if path.startswith("/app"):
                    page.locator('#main[aria-busy="false"]').wait_for()
                if size == "mobile" and name == "13-workspaces-dialog":
                    page.get_by_role("button", name="Toggle navigation").click()
                for step in after:
                    step(page)
                page.wait_for_timeout(120)
                overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                if overflow > 0:
                    problems.append(f"{size} {name}: page is {overflow}px too wide")
                page.screenshot(path=out / "screens" / size / f"{name}.png", full_page=not page.locator("dialog[open]").count(),
                                animations="disabled", style=".action-bar { position: static !important }")
                if size == "desktop" and name == "15-client-report":
                    page.pdf(path=out / "client-report.pdf", format="A4", margin=dict.fromkeys(("top", "bottom", "left", "right"), "16mm"))
                problems += [f"{size} {name}: {error}" for error in errors]
            except Exception as exc:  # Keep capturing: one broken screen should not hide the rest.
                problems.append(f"{size} {name}: {str(exc).splitlines()[0]}")
            context.close()
        browser.close()
    return problems


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "artifacts" / "design-handoff"
    marker = out / ".design-capture"
    if out.exists() and any(out.iterdir()):
        if not marker.exists():
            print(f"{out} has files this tool did not make. Choose an empty folder.", file=sys.stderr)
            return 1
        shutil.rmtree(out)
    for size in SIZES:
        (out / "screens" / size).mkdir(parents=True)
    marker.touch()
    # On Windows a stopped server can hold its database open for a moment.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        with server(Path(folder), "local") as (local, database), server(
            Path(folder), "public", SIGNALOPS_PUBLIC="1", SIGNALOPS_HASH_SALT="design-capture",
        ) as (public, _):
            BASE.update(local=local, public=public)
            rows = screens(seed(local, database, out))
            jobs = [(size, rows[start::3], out) for size in SIZES for start in range(3)]
            with ThreadPoolExecutor(6) as pool:
                problems = [item for found in pool.map(capture, jobs) for item in found]
    styles = out / "current-styles"
    styles.mkdir()
    for name in ("tokens.css", "app.css", "home.css", "report.css", "favicon.svg", "og-image.png"):
        shutil.copy(ROOT / "web" / name, styles / name)
    shutil.copytree(ROOT / "web" / "fonts", styles / "fonts")
    for brief in (ROOT / "docs" / "design").glob("*.md"):
        shutil.copy(brief, out / brief.name)
    count = len(list((out / "screens").rglob("*.png")))
    print(f"{count} screens in {out}")
    print("\n".join(problems) or "No overflow or script errors.")
    return bool(problems)


if __name__ == "__main__":
    raise SystemExit(main())
