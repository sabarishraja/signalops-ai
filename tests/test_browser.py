import csv
import io
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect, sync_playwright  # noqa: E402



BROWSER_SERVER = """
import sys
import time

import uvicorn
from signalops import providers
from signalops.models import Evidence


def public_page(url, account_id):
    assert url == "https://live-probe.example/announcement"
    time.sleep(2)
    return Evidence(
        id=account_id + "-public", title="Public announcement",
        url=url, excerpt="Live Probe announced a new AI product for its customers.",
        retrieved_at="2026-12-07T19:00:00+00:00", source_type="Public webpage",
        published_at="2026-12-01", origin="Controlled public fetch",
    )


providers.fetch_public_page = public_page
providers.fetch_page_and_links = lambda url, account_id: (public_page(url, account_id), [])
uvicorn.run("signalops.main:app", port=int(sys.argv[1]))
"""


@pytest.fixture(scope="module")
def website(tmp_path_factory):
    yield from serve(tmp_path_factory.mktemp("browser"), {})


@pytest.fixture(scope="module")
def public_website(tmp_path_factory):
    yield from serve(tmp_path_factory.mktemp("public"), {"SIGNALOPS_PUBLIC": "1", "SIGNALOPS_HASH_SALT": "browser-test"})


def serve(folder, extra):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ | {
        "SIGNALOPS_DB": str(folder / "browser.sqlite3"),
        "OPENAI_API_KEY": "", "OPENAI_MODEL": "", "TAVILY_API_KEY": "", "HUBSPOT_TOKEN": "",
        "SIGNALOPS_WEBHOOK_URL": "", "SIGNALOPS_SECRET_KEY": "P1ykmyJ4bS6rC4O9ZxQ3tWQf0n0b3Jq6l2lH7cGdKqY=",
        "SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS": "1", **extra,  # No DNS lookups from the test server.
    }
    with (folder / "server.log").open("w+", encoding="utf-8") as log:
        with subprocess.Popen(
            [sys.executable, "-c", BROWSER_SERVER, str(port)],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        ) as process:
            try:
                with httpx.Client(timeout=0.5, trust_env=False) as client:
                    for _ in range(100):
                        try:
                            if client.get(base_url + "/api/health").is_success:
                                break
                        except httpx.RequestError:
                            pass
                        if process.poll() is not None:
                            break
                        time.sleep(0.1)
                    else:
                        raise AssertionError("Local server did not start")
                if process.poll() is not None:
                    log.seek(0)
                    raise AssertionError(log.read())
                yield base_url, folder / "browser.sqlite3"
            finally:
                process.terminate()


@pytest.fixture
def page(website):
    yield from browse(website[0])


@pytest.fixture
def public_page(public_website):
    yield from browse(public_website[0])


def browse(base_url):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(base_url=base_url, viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(7000)
        remote = []
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def local_only(route):
            if route.request.url.startswith(base_url + "/"):
                route.continue_()
            else:
                remote.append(route.request.url)
                route.abort()

        page.route("**/*", local_only)
        yield page
        assert not errors, errors
        assert not remote, remote
        browser.close()


def screenshot(page, name):
    output = os.getenv("SIGNALOPS_SCREENSHOTS")
    if output:
        target = Path(output) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=target, full_page=False, animations="disabled", style="#toast { visibility: hidden }")


def test_front_page_hero_marks_reveal_sources(page):
    page.goto("/")
    expect(page.get_by_role("heading", level=1)).to_have_text("Every line in your outreach traces to a source.")
    first = page.locator("mark").first
    first.focus()
    expect(first.locator(".note")).to_be_visible()
    expect(first.locator(".note")).to_contain_text("careers page")
    page.get_by_role("link", name="Open the live demo").first.click()
    expect(page).to_have_url(re.compile(r"/app$"))
    expect(page.get_by_role("link", name=re.compile("^Aster Relay")).first).to_be_visible()


def test_front_page_fits_a_phone(page):
    page.set_viewport_size({"width": 360, "height": 780})
    page.goto("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 360


def test_old_hash_links_reach_the_dashboard(page):
    page.goto("/#campaigns")
    expect(page).to_have_url(re.compile(r"/app#campaigns$"))
    expect(page.get_by_role("heading", name="Campaigns", exact=True)).to_be_visible()


def test_offline_demo_workflow(page):
    page.goto("/app")
    expect(page.get_by_role("link", name=re.compile("^Aster Relay")).first).to_be_visible()
    screenshot(page, "overview.png")
    page.locator('nav a[href="#campaigns"]').click()
    page.get_by_role("button", name=re.compile("run campaign", re.I)).first.click()
    page.locator('nav a[href="#activity"]').click()
    expect(page.get_by_test_id("agent-step").first).to_be_visible(timeout=12000)
    expect(page.get_by_test_id("run-status")).to_have_count(2)
    expect(page.get_by_test_id("run-status").first).to_have_text("Completed", timeout=12000)
    screenshot(page, "activity.png")

    page.locator('nav a[href="#accounts"]').click()
    search = page.get_by_role("searchbox").first
    search.fill("Aster")
    expect(page.get_by_test_id("account-row")).to_have_count(1)
    expect(page.get_by_role("link", name=re.compile("^Aster Relay"))).to_be_visible()
    page.get_by_role("link", name=re.compile("^Aster Relay")).click()
    expect(page.get_by_test_id("score-dimension")).to_have_count(6)
    expect(page.get_by_text("Kong AI Gateway", exact=True).first).to_be_visible()
    expect(page.get_by_role("heading", name="Buying signals", exact=True)).to_be_visible()
    page.locator('button[data-action="show-evidence"]').first.click()
    source = page.get_by_role("dialog")
    expect(source).to_be_visible()
    expect(source.get_by_text("Simulated source", exact=True)).to_be_visible()
    expect(source.get_by_text(re.compile("announced the launch", re.I))).to_be_visible()
    page.keyboard.press("Escape")
    expect(source).not_to_be_visible()
    screenshot(page, "account.png")

    page.get_by_role("link", name=re.compile("edit outreach|open studio", re.I)).first.click()
    editor = page.locator("textarea").first
    expect(editor).to_be_visible()
    editor.fill(editor.input_value() + "\nThanks for considering.")
    page.get_by_role("button", name=re.compile("save draft", re.I)).click()
    approve = page.get_by_role("button", name=re.compile("approve draft", re.I))
    expect(approve).to_be_enabled()
    approve.click()
    expect(page.get_by_text("Approved", exact=True).first).to_be_visible()
    screenshot(page, "outreach.png")
    page.reload()
    expect(page.get_by_text("Approved", exact=True).first).to_be_visible()

    with page.expect_download() as download_info:
        page.get_by_text("Export approved CSV", exact=True).first.click()
    download = download_info.value
    reader = csv.reader(io.StringIO(Path(download.path()).read_text(encoding="utf-8-sig")))
    assert any("Thanks for considering." in field for row in reader for field in row)


def test_create_campaign_and_distinguish_modes(page):
    page.goto("/app#campaigns")
    page.get_by_role("button", name=re.compile("new campaign", re.I)).first.click()
    page.get_by_label(re.compile("campaign name", re.I)).fill("Browser validation campaign")
    mode = page.get_by_label(re.compile("research mode", re.I))
    expect(mode.locator("option")).to_have_count(2)
    mode.select_option("live")
    expect(mode).to_have_value("live")
    page.get_by_role("button", name="Create campaign").click()
    expect(page.get_by_role("alert")).to_contain_text("company domain or public research URL")
    page.get_by_role("button", name="Use suggested public URLs").click()
    expect(page.get_by_label("Public research URLs")).to_have_value(re.compile(r"^https://"))
    mode.select_option("demo")
    page.get_by_role("button", name=re.compile("create campaign", re.I)).last.click()
    expect(page.get_by_text("Browser validation campaign", exact=True).first).to_be_visible()
    page.locator('nav a[href="#settings"]').click()
    expect(page.get_by_text(re.compile("demo|fixture", re.I)).first).to_be_visible()


def test_draft_lines_use_source_marks(page):
    page.goto("/app#outreach")
    sourced = page.locator(".draft-line.line-evidence").first
    expect(sourced.locator(".line-text mark.mark-src")).to_be_visible()
    expect(sourced.locator(".source-number")).to_have_text(re.compile(r"^\d+$"))
    seller = page.locator(".draft-line.line-seller .line-text mark.mark-sel")
    if seller.count():
        expect(seller.first).to_be_visible()


def test_line_by_line_sources_and_agent_trace(page):
    page.goto("/app#outreach")
    lines = page.get_by_test_id("draft-line")
    expect(page.get_by_role("heading", name="Line by line", exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(r"claim lines traced"))).to_be_visible()
    expect(lines.filter(has_text="Source").first).to_be_visible()
    lines.filter(has_text="Source").first.locator('button[data-action="show-evidence"]').click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    page.locator('nav a[href="#activity"]').click()
    # Activity lists every run, newest first. A re-run with unchanged sources keeps reviewed drafts and has no
    # Fact-checker turn, so look at a step where the crew wrote, whichever run it belongs to.
    step = (page.get_by_test_id("agent-step").filter(has_text="Outreach Generation")
            .filter(has_not_text="reviewed drafts were kept").first)
    step.locator("summary").click()
    trace = step.get_by_test_id("agent-trace")
    expect(trace).to_contain_text("Writer")
    expect(trace).to_contain_text("Fact-checker")


def test_campaign_uses_selected_seller_profile(page):
    page.goto("/app#campaigns")
    page.get_by_role("button", name=re.compile("new campaign", re.I)).first.click()
    page.get_by_label(re.compile("campaign name", re.I)).fill("Lumen prospects")
    seller = page.get_by_label("Seller profile")
    expect(seller).to_have_value("kong")
    focus = page.get_by_label("Product focus")
    expect(focus.locator("option", has_text="Kong Gateway")).to_have_count(1)
    seller.select_option("lumen")
    expect(focus.locator("option", has_text="Lumen Traces")).to_have_count(1)
    expect(focus.locator("option", has_text="Kong Gateway")).to_have_count(0)
    page.get_by_role("button", name=re.compile("create campaign", re.I)).last.click()
    card = page.locator("article.campaign-card", has_text="Lumen prospects")
    expect(card).to_contain_text("Lumen Telemetry (fictional example)")
    page.locator('nav a[href="#settings"]').click()
    expect(page.get_by_role("heading", name="Kong", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", name="Lumen Telemetry (fictional example)", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", name="Lumen AI Observability", exact=True)).to_be_visible()


def test_public_banner_shows_runs_left(public_page):
    public_page.goto("/app")
    expect(public_page.get_by_role("status").filter(has_text="Public demo")).to_have_text(
        "Public demo · data resets daily · live runs left today: 3"
    )
    public_page.locator('nav a[href="#settings"]').click()
    expect(public_page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    expect(public_page.get_by_role("button", name="Reset demo")).to_have_count(0)


def test_settings_shows_integrations(page):
    page.goto("/app#settings")
    panel = page.locator("section, article, div.panel").filter(has=page.get_by_role("heading", name="Integrations", exact=True)).first
    expect(panel).to_contain_text("Webhook")
    expect(panel).to_contain_text("Not connected")
    expect(panel).to_contain_text("SIGNALOPS_WEBHOOK_URL")


def test_mobile_navigation_stays_in_viewport(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/app")
    expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("button", name="Toggle navigation").click()
    page.locator('nav a[href="#accounts"]').click()
    expect(page.get_by_role("heading", name="Accounts", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_live_shortcut_launches_a_fresh_run_and_opens_scoped_results(page):
    page.goto("/app")
    page.get_by_role("button", name="Run live research", exact=True).click()
    source_urls = page.get_by_label("Public research URLs")
    expect(source_urls).to_have_value(re.compile(r"^https://"))
    source_urls.fill("https://live-probe.example/announcement")
    with page.expect_request(lambda request: request.url.endswith("/api/campaigns") and request.method == "POST") as submitted:
        page.get_by_role("button", name="Start live run").click()
    payload = submitted.value.post_data_json
    assert payload["mode"] == "live"
    assert payload["urls"] == ["https://live-probe.example/announcement"]

    expect(page.get_by_role("heading", name="Agent Activity")).to_be_visible()
    expect(page.get_by_text("Fetching public sources", exact=False).first).to_be_visible()
    expect(page.get_by_test_id("run-status").first).to_have_text("Completed", timeout=12000)
    page.get_by_role("link", name="View researched accounts").first.click()
    expect(page.get_by_test_id("account-row")).to_have_count(1)
    page.get_by_role("link", name=re.compile(r"live-probe\.example")).click()
    page.locator('button[data-action="show-evidence"]').first.click()
    source = page.get_by_role("dialog")
    expect(source.get_by_text("Public source", exact=True)).to_be_visible()
    expect(source.get_by_role("link", name="Open public source")).to_have_attribute(
        "href", "https://live-probe.example/announcement"
    )


def test_repair_existing_failed_campaign_in_activity(page, website):
    from signalops.models import CampaignInput, Run, now
    from signalops.store import Store

    _, database = website
    store = Store(database)
    campaign = store.create_campaign(CampaignInput(name="AI platform teams", mode="live"))
    stamp = now()
    run = Run(id="legacy-failed-campaign", campaign_id=campaign.id, started_at=stamp, finished_at=stamp, status="failed")
    with store.connect(write=True) as connection:
        store.write_run(connection, run)

    page.goto("/app#activity")
    page.get_by_role("button", name="Add research sources").first.click()
    page.get_by_label("Public research URLs").fill("https://live-probe.example/announcement")
    page.get_by_role("button", name="Save sources and retry").click()
    expect(page.get_by_test_id("run-status").first).to_have_text("Completed", timeout=12000)
    assert store.campaign(campaign.id).urls == ["https://live-probe.example/announcement"]
    assert store.run(run.id).status == "completed"


def test_your_company_without_a_model_explains_and_shows_an_example(page):
    page.goto("/app#company")
    expect(page.get_by_role("heading", name="Your company", exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile("needs a model"))).to_be_visible()
    example = page.get_by_test_id("seller-profile").first
    expect(example).to_contain_text("Lumen Traces")
    expect(example.get_by_role("link", name="example.com/lumen/traces")).to_be_visible()


def test_generated_profile_shows_sources_and_starts_a_campaign(page, website):
    import json

    from signalops.models import SellerProfile
    from signalops.providers import HERE
    from signalops.store import Store

    lumen = json.loads((HERE / "sellers" / "lumen.json").read_text(encoding="utf-8"))
    profile = SellerProfile.model_validate(dict(
        lumen, id="site-acme-example-com-beef", name="Acme Relay", origin="Generated from 3 public pages of acme.example.com",
    ))
    Store(website[1]).save_seller_profile(profile, None)

    page.goto("/app#company")
    card = page.get_by_test_id("seller-profile").filter(has_text="Acme Relay")
    expect(card).to_contain_text("Generated from 3 public pages of acme.example.com")
    expect(card).to_contain_text("Microservices migration")
    card.get_by_role("button", name="Find accounts for this profile").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.locator("#campaign-seller")).to_have_value("site-acme-example-com-beef")
    expect(dialog.locator("#campaign-mode")).to_have_value("live")


def test_generated_profile_can_be_edited_and_deleted(page, website):
    import json

    from signalops.models import SellerProfile
    from signalops.providers import HERE
    from signalops.store import Store

    lumen = json.loads((HERE / "sellers" / "lumen.json").read_text(encoding="utf-8"))
    profile = SellerProfile.model_validate(dict(
        lumen, id="site-acme-example-com-cafe", name="Acme Audit", origin="Generated from 2 public pages of acme.example.com",
    ))
    store = Store(website[1])
    store.save_seller_profile(profile, None)

    page.goto("/app#company")
    card = page.get_by_test_id("seller-profile").filter(has_text="Acme Audit")
    card.get_by_role("button", name="Edit profile").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Company description").fill("Acme Audit helps teams pass security audits.")
    first = dialog.locator("fieldset.edit-product").first
    first.get_by_label("Compliance program").check()
    dialog.get_by_role("button", name="Save profile").click()
    expect(dialog).to_be_hidden()
    expect(card).to_contain_text("Acme Audit helps teams pass security audits.")
    expect(card).to_contain_text("Compliance program")
    expect(card).to_contain_text("Edited by hand")
    saved = store.seller_profile(profile.id)[0]
    assert "compliance" in saved.products[0].categories and saved.edited_at

    card.get_by_role("button", name="Delete").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete profile").click()
    expect(page.get_by_test_id("seller-profile").filter(has_text="Acme Audit")).to_have_count(0)
    assert store.seller_profile(profile.id) is None


def test_watch_a_campaign_and_review_changes(page, website):
    base_url, _ = website
    with httpx.Client(base_url=base_url, trust_env=False, timeout=10) as api:
        campaign = api.post("/api/campaigns", json={"name": "Watched demo", "mode": "demo", "account_limit": 6}).json()
        for _ in range(2):  # The first run sets the baseline; the second finds the follow-up sources.
            run = api.post(f"/api/campaigns/{campaign['id']}/run").json()
            for _ in range(100):
                if api.get(f"/api/runs/{run['id']}").json()["status"] not in ("queued", "running"):
                    break
                time.sleep(0.1)

    page.goto("/app#campaigns")
    card = page.locator("article.campaign-card").filter(has_text="Watched demo")
    card.get_by_role("button", name="Watch").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("How often").select_option("24")
    dialog.get_by_role("button", name="Start watching").click()
    expect(card).to_contain_text("Daily watch")

    page.get_by_role("link", name=re.compile("Monitoring")).click()
    expect(page.get_by_role("heading", name="Monitoring", exact=True)).to_be_visible()
    expect(page.get_by_role("table", name="Watched campaigns")).to_contain_text("Watched demo")
    harbor = page.get_by_test_id("alert").filter(has_text="Harbor Ledger").filter(has_text="Compliance program")
    expect(harbor.first).to_contain_text("New signal")
    harbor.first.get_by_role("button", name="Security note · PCI DSS").click()
    expect(page.get_by_role("dialog")).to_contain_text("PCI DSS certification audit")
    page.get_by_role("dialog").get_by_role("button", name="Close dialog").click()

    harbor.first.get_by_role("link", name="Harbor Ledger").click()
    changes = page.locator("section, .panel").filter(has=page.get_by_role("heading", name="What changed"))
    expect(changes.first).to_contain_text("Compliance program")
    page.go_back()

    page.get_by_role("button", name="Mark all read").click()
    expect(page.locator('nav a[href="#monitoring"] .nav-count')).to_have_count(0)
    expect(page.get_by_test_id("alert").filter(has_text="Unread")).to_have_count(0)


def test_campaign_imports_companies_from_a_crm_csv(page):
    page.goto("/app#campaigns")
    page.get_by_role("button", name="New campaign").first.click()
    dialog = page.get_by_role("dialog")
    rows = ['Record ID,Company name,"Company Domain Name"', '1,"Aster Relay, Inc.",https://www.aster-relay.example/about',
            '2,Harbor Ledger,harbor-ledger.example', '3,Harbor again,harbor-ledger.example']
    rows += [f"{n},Filler {n},filler{n}.example" for n in range(4, 20)]
    dialog.get_by_label("Import companies from a CSV").set_input_files(
        files=[{"name": "hubspot.csv", "mimeType": "text/csv", "buffer": "\n".join(rows).encode()}])
    expect(dialog.get_by_role("status")).to_contain_text("Imported 12 of 18 companies from the “Company Domain Name” column")
    lines = dialog.get_by_label("Companies or domains").input_value().splitlines()
    assert lines[:2] == ["aster-relay.example", "harbor-ledger.example"] and len(lines) == 12
    expect(dialog.get_by_label("Account limit")).to_have_value("12")


def test_client_workspaces_keep_campaigns_apart(page):
    page.goto("/app#campaigns")
    switch = page.locator("#sidebar").get_by_role("button", name=re.compile("Switch workspace"))
    expect(switch).to_contain_text("My workspace")
    expect(page.locator("article.campaign-card").filter(has_text="API & AI infrastructure signals")).to_have_count(1)

    switch.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("New workspace").fill("Acme Corp")
    dialog.get_by_role("button", name="Create workspace").click()
    expect(switch).to_contain_text("Acme Corp")
    expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
    page.locator('nav a[href="#campaigns"]').click()
    expect(page.locator("article.campaign-card")).to_have_count(0)

    page.get_by_role("button", name=re.compile("new campaign", re.I)).first.click()
    page.get_by_label(re.compile("campaign name", re.I)).fill("Acme prospects")
    page.get_by_role("button", name=re.compile("create campaign", re.I)).last.click()
    expect(page.locator("article.campaign-card").filter(has_text="Acme prospects")).to_have_count(1)
    screenshot(page, "workspaces.png")

    switch.click()
    page.get_by_role("dialog").get_by_role("listitem").filter(has_text="My workspace").get_by_role("button", name="Open").click()
    expect(switch).to_contain_text("My workspace")
    expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
    page.locator('nav a[href="#campaigns"]').click()
    expect(page.locator("article.campaign-card").filter(has_text="Acme prospects")).to_have_count(0)
    expect(page.locator("article.campaign-card").filter(has_text="API & AI infrastructure signals")).to_have_count(1)

    # Rename and delete from Settings, in the client workspace.
    switch.click()
    page.get_by_role("dialog").get_by_role("listitem").filter(has_text="Acme Corp").get_by_role("button", name="Open").click()
    expect(switch).to_contain_text("Acme Corp")
    expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
    page.locator('nav a[href="#settings"]').click()
    rename = page.locator("#workspace-rename-form")
    rename.get_by_label("Name").fill("Acme Corporation")
    rename.get_by_role("button", name="Rename").click()
    expect(switch).to_contain_text("Acme Corporation")
    page.get_by_role("button", name="Delete workspace").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete workspace").click()
    expect(switch).to_contain_text("My workspace")
    switch.click()
    expect(page.get_by_role("dialog").get_by_role("listitem")).to_have_count(1)


def test_two_tabs_stay_in_their_own_workspaces(page, website):
    base_url, _ = website
    with httpx.Client(base_url=base_url, trust_env=False, timeout=10) as api:
        client = api.post("/api/workspaces", json={"name": "Tab client"}).json()
        api.post("/api/campaigns", json={"name": "Tab client campaign"}, headers={"X-SignalOps-Workspace": client["id"]})
    try:
        page.goto("/app#campaigns")
        expect(page.locator("article.campaign-card").filter(has_text="API & AI infrastructure signals")).to_have_count(1)
        with page.expect_popup() as opened:  # A second tab in the same browser, sharing its cookies.
            page.evaluate("window.open('/app#campaigns')")
        other = opened.value
        switch = other.locator("#sidebar").get_by_role("button", name=re.compile("Switch workspace"))
        switch.click()
        other.get_by_role("dialog").get_by_role("listitem").filter(has_text="Tab client").get_by_role("button", name="Open").click()
        expect(switch).to_contain_text("Tab client")
        # The first tab still works in My workspace after the second tab switched.
        page.locator('nav a[href="#accounts"]').click()
        page.locator('nav a[href="#campaigns"]').click()
        expect(page.locator("article.campaign-card").filter(has_text="Tab client campaign")).to_have_count(0)
        expect(page.locator("article.campaign-card").filter(has_text="API & AI infrastructure signals")).to_have_count(1)
        page.locator("button[data-action=export]").click()
        link = page.get_by_role("dialog").get_by_role("link", name="Export approved CSV")
        expect(link).to_have_attribute("href", re.compile(r"workspace=default"))
        other.close()
    finally:
        with httpx.Client(base_url=base_url, trust_env=False, timeout=10) as api:
            api.delete(f"/api/workspaces/{client['id']}")


def test_client_workspace_saves_its_own_integrations(page, website):
    base_url, _ = website
    with httpx.Client(base_url=base_url, trust_env=False, timeout=10) as api:
        client = api.post("/api/workspaces", json={"name": "Integrations client"}).json()
    try:
        page.goto("/app#settings")
        switch = page.locator("#sidebar").get_by_role("button", name=re.compile("Switch workspace"))
        switch.click()
        page.get_by_role("dialog").get_by_role("listitem").filter(has_text="Integrations client").get_by_role("button", name="Open").click()
        expect(switch).to_contain_text("Integrations client")
        expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
        page.locator('nav a[href="#settings"]').click()
        form = page.locator("#integrations-form")
        expect(form).to_contain_text("Client workspaces never use the server")
        form.get_by_label("Webhook URL").fill("https://hooks.example.com/client-secret-path")
        form.get_by_label("Webhook signing secret").fill("very-secret")
        form.get_by_role("button", name="Save integrations").click()
        panel = page.locator("div.panel, section").filter(has=page.get_by_role("heading", name="Integrations", exact=True)).first
        expect(panel).to_contain_text("hooks.example.com · signed")
        expect(panel).to_contain_text("Saved for this workspace")
        expect(page.locator("body")).not_to_contain_text("client-secret-path")
        expect(page.locator("#integrations-form").get_by_label("Webhook URL")).to_have_value("")
        screenshot(page, "integrations.png")
        page.get_by_role("button", name="Remove webhook").click()
        expect(panel).to_contain_text("Not connected")
    finally:
        with httpx.Client(base_url=base_url, trust_env=False, timeout=10) as api:
            api.delete(f"/api/workspaces/{client['id']}")


def test_review_queue_approves_and_moves_on(page):
    page.goto("/app#review")
    card = page.get_by_test_id("review-draft")
    expect(card).to_be_visible()
    expect(card.get_by_test_id("draft-line").first).to_be_visible()
    expect(card.locator(".line-quote").first).to_contain_text("“")  # What the source says, without a click.
    screenshot(page, "review-queue.png")
    first = card.get_attribute("data-draft-id")
    page.get_by_role("button", name="Skip", exact=True).click()
    expect(card).not_to_have_attribute("data-draft-id", first)
    page.get_by_role("button", name="Back", exact=True).click()
    expect(card).to_have_attribute("data-draft-id", first)
    page.get_by_label("Checks").select_option("ready")
    current = card.get_attribute("data-draft-id")
    page.get_by_role("button", name="Approve and next", exact=True).click()
    expect(card).not_to_have_attribute("data-draft-id", current)
    expect(page.locator("#review-title")).to_be_focused()
    card.locator('button[data-action="show-evidence"]').first.click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    channel = card.get_attribute("data-channel")
    page.get_by_role("link", name="Edit in Studio").click()
    expect(page.locator(f"#studio-tab-{channel}")).to_have_attribute("aria-selected", "true")


def test_review_queue_fits_a_phone(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/app#review")
    expect(page.get_by_test_id("review-draft")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    screenshot(page, "review-queue-mobile.png")


def test_client_report_opens_from_a_campaign(page):
    page.goto("/app#campaigns")
    page.get_by_role("link", name="Client report").first.click()
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(page.get_by_role("button", name="Print or save as PDF")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    screenshot(page, "client-report.png")


def test_approving_an_unsourced_line_asks_first(page, website):
    with httpx.Client(base_url=website[0], trust_env=False, timeout=10) as api:
        campaign = api.post("/api/campaigns", json={"name": "Unsourced line", "mode": "demo", "account_limit": 1}).json()
        api.post(f"/api/campaigns/{campaign['id']}/run")
        for _ in range(100):
            if api.get("/api/runs", params={"campaign_id": campaign["id"]}).json()[0]["status"] == "completed":
                break
            time.sleep(0.1)
        row = api.get("/api/accounts", params={"campaign_id": campaign["id"]}).json()[0]
        draft = next(item for item in api.get(f"/api/accounts/{row['id']}").json()["drafts"] if item["channel"] == "linkedin")
        api.patch(f"/api/drafts/{draft['id']}", json={"body": draft["body"] + " Congrats on closing your Series C!"})
    page.goto(f"/app#outreach/{row['id']}?channel=linkedin")
    expect(page.get_by_text("1 line without a source").first).to_be_visible()
    page.get_by_role("button", name="Approve draft").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Congrats on closing your Series C!")
    dialog.get_by_role("button", name="Go back").click()
    page.get_by_role("button", name="Approve draft").click()
    dialog.get_by_role("button", name="Approve anyway").click()
    expect(page.locator(".studio-head")).to_contain_text("Approved")
