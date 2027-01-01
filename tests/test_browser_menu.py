"""The menu: six sections, each with links to its pages. Used the way a person would."""

import re
import time

import httpx
import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, demo_account, public_website, screenshot, website  # noqa: E402, F401
from tests.test_browser_accounts import OWNER, Site, no_overflow, open_link, sign_in  # noqa: E402
from tests.test_browser_companies import ANA, register, serve, service_settings  # noqa: E402

MENU = ["Overview", "Review", "Campaigns", "Accounts", "Agents", "Settings"]
# Every address: its section, its own name, and the words its breadcrumb ends with.
ADDRESSES = [
    ("overview", "Overview", "Overview", "Overview"),
    ("results", "Overview", "Results", "Overview / Results"),
    ("review", "Review", "Waiting for review", "Review / Waiting for review"),
    ("outreach", "Review", "Outreach Studio", "Review / Outreach Studio"),
    ("outreach?channel=linkedin", "Review", "Outreach Studio", "Review / Outreach Studio"),
    ("campaigns", "Campaigns", "Campaigns", "Campaigns"),
    ("accounts", "Accounts", "Accounts", "Accounts"),
    ("accounts?campaign=none", "Accounts", "Accounts", "Accounts"),
    ("signals", "Accounts", "Buying signals", "Accounts / Buying signals"),
    ("monitoring", "Accounts", "Monitoring", "Accounts / Monitoring"),
    ("agents", "Agents", "Agents", "Agents"),
    ("activity", "Agents", "Activity", "Agents / Activity"),
    ("settings", "Settings", "Settings", "Settings"),
    ("company", "Settings", "Your company", "Settings / Your company"),
    ("audit", "Settings", "Audit log", "Settings / Audit log"),
]
OWN_PAGE = {"Overview": "overview", "Review": "review", "Campaigns": "campaigns", "Accounts": "accounts", "Agents": "agents", "Settings": "settings"}


@pytest.fixture
def page(website):  # noqa: F811
    yield from browse(website[0])


@pytest.fixture
def public_page(public_website):  # noqa: F811
    yield from browse(public_website[0])


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("menu"), service_settings):
        yield Site(*found)


@pytest.fixture
def service_page(service):
    yield from browse(service.base_url)


def menu(page):
    return page.get_by_role("navigation", name="Main navigation")


def links(page, section):
    return page.get_by_role("navigation", name=section + " pages", exact=True)


def visit(page, address):
    page.goto("/app#" + address)
    expect(page.locator("body")).to_have_attribute("data-page", address.split("?")[0].split("/")[0])
    expect(page.locator("#main")).to_have_attribute("aria-busy", "false")


def test_every_address_opens_with_its_section_marked(page):
    for address, section, name, trail in ADDRESSES:
        visit(page, address)
        expect(menu(page).get_by_role("link")).to_have_text([re.compile("^" + item) for item in MENU])
        marked = menu(page).locator("[aria-current]")
        expect(marked).to_have_count(1)
        expect(marked).to_contain_text(section)
        own = address.split("?")[0] == OWN_PAGE[section]
        expect(marked).to_have_attribute("aria-current", "page" if own else "true")
        expect(page.locator(".breadcrumb")).to_contain_text(trail)
        expect(page).to_have_title(name + " · SignalOps")
        assert page.evaluate("location.hash") == "#" + address
        current = page.locator("#section-links [aria-current]")
        if section != "Campaigns":
            expect(current).to_have_count(1)
            expect(current).to_contain_text(name)
            expect(current).to_have_attribute("aria-current", "page")
    visit(page, "campaigns")
    expect(page.locator("#section-links nav")).to_have_count(0)


def test_the_links_open_their_pages(page):
    page.goto("/app")
    menu(page).get_by_role("link", name="Accounts").click()
    expect(page.get_by_role("heading", name="Accounts", level=1)).to_be_visible()
    expect(links(page, "Accounts").get_by_role("link")).to_have_text(["Accounts", "Buying signals", "Monitoring"])
    links(page, "Accounts").get_by_role("link", name="Buying signals").click()
    expect(page.get_by_role("heading", name="Buying signals", level=1)).to_be_visible()
    screenshot(page, "menu-signals.png")
    page.locator(".breadcrumb").get_by_role("link", name="Accounts").click()
    expect(page.get_by_role("heading", name="Accounts", level=1)).to_be_visible()
    menu(page).get_by_role("link", name="Review").click()
    expect(links(page, "Review").get_by_role("link")).to_have_text(["Waiting for review", "Outreach Studio"])
    screenshot(page, "menu-review.png")
    menu(page).get_by_role("link", name="Agents").click()
    expect(links(page, "Agents").get_by_role("link")).to_have_text(["Agents", "Activity"])
    menu(page).get_by_role("link", name="Settings").click()
    expect(links(page, "Settings").get_by_role("link", name="Your company")).to_be_visible()
    expect(links(page, "Settings").get_by_role("link", name="Team")).to_have_count(0)  # A team needs accounts.
    screenshot(page, "menu-settings.png")


def test_one_record_has_a_way_back_in_place_of_the_links(page, website):  # noqa: F811
    account = demo_account(website, "Menu record")
    agent = httpx.get(website[0] + "/api/agents", trust_env=False).json()[0]
    for address, section, within in ((f"account/{account['id']}", "Accounts", account["name"]), (f"agents/{agent['key']}", "Agents", agent["name"]),
                                     ("agents/new", "Agents", "New"), ("campaigns/new", "Campaigns", "New")):
        visit(page, address)
        expect(page.locator(".breadcrumb")).to_contain_text(f"{section} / {within}")
        expect(page.locator("#section-links nav")).to_have_count(0)
        expect(menu(page).locator("[aria-current]")).to_have_attribute("aria-current", "true")
        expect(menu(page).locator("[aria-current]")).to_contain_text(section)
        page.locator(".breadcrumb").get_by_role("link", name=section, exact=True).click()
        expect(page.get_by_role("heading", name=section, level=1, exact=True)).to_be_visible()


def test_the_counts_show_on_the_section_and_on_monitoring(page, website):  # noqa: F811
    account = demo_account(website, "Menu counts", 3)
    with httpx.Client(base_url=website[0], trust_env=False, timeout=20) as api:
        api.post(f"/api/campaigns/{account['campaign_id']}/run").raise_for_status()  # The second check finds changes.
        for _ in range(100):
            unread = sum(not item["read"] for item in api.get("/api/alerts").json())
            if unread and all(run["status"] == "completed" for run in api.get("/api/runs").json()):
                break
            time.sleep(0.1)
        waiting = sum(len(item["drafts"]) for item in api.get("/api/review").json())
    visit(page, "accounts")
    expect(menu(page).get_by_label(f"{waiting} drafts waiting")).to_have_text(str(waiting))
    expect(menu(page).get_by_label(f"{unread} unread changes")).to_have_text(str(unread))
    expect(links(page, "Accounts").get_by_role("link", name="Monitoring").locator(".nav-count")).to_have_text(str(unread))
    links(page, "Accounts").get_by_role("link", name="Monitoring").click()
    expect(page.get_by_role("heading", name="Monitoring", level=1)).to_be_visible()
    screenshot(page, "menu-monitoring.png")
    page.get_by_role("button", name="Mark all read").click()
    expect(page.get_by_label("unread changes")).to_have_count(0)


def test_a_phone_scrolls_the_links_and_never_the_page(page):
    for width in (390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        for address, section, name, _ in ADDRESSES:
            visit(page, address)
            no_overflow(page)
            if section in ("Overview", "Campaigns"):
                continue
            heights = links(page, section).get_by_role("link").evaluate_all("items => items.map(item => item.getBoundingClientRect().height)")
            assert heights and min(heights) >= 44
            expect(links(page, section).get_by_role("link", name=name)).to_be_in_viewport(ratio=1)
            if width == 390:
                screenshot(page, f"menu-{address.split('?')[0]}-phone.png")
    row = links(page, "Settings")
    row.evaluate("row => { row.style.fontSize = '200%' }")  # Larger text makes the row longer than the screen.
    assert row.evaluate("row => row.scrollWidth > row.clientWidth")
    no_overflow(page)
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="Toggle navigation").click()
    expect(menu(page).get_by_role("link", name="Accounts")).to_be_visible()
    screenshot(page, "menu-open-phone.png")
    menu(page).get_by_role("link", name="Accounts").click()
    expect(page.get_by_role("button", name="Toggle navigation")).to_have_attribute("aria-expanded", "false")


def test_the_public_demo_has_no_audit_log_and_its_note_covers_no_link(public_page):
    page = public_page
    for width in (390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        visit(page, "settings")
        row = links(page, "Settings")
        expect(row.get_by_role("link")).to_have_text(["Settings", "Your company"])
        note = page.locator(".data-note.public").bounding_box()
        assert row.get_by_role("link").first.bounding_box()["y"] >= note["y"] + note["height"]
        screenshot(page, f"menu-public-{width}.png")
        visit(page, "review")
        note = page.locator(".data-note.public").bounding_box()
        assert links(page, "Review").get_by_role("link").first.bounding_box()["y"] >= note["y"] + note["height"]
        screenshot(page, f"menu-public-review-{width}.png")


def test_who_sees_team_the_audit_log_and_the_console(service_page, service):
    page = service_page
    register(page, service, ANA, "Acme", "acme.example")
    visit(page, "team")
    expect(links(page, "Settings").get_by_role("link")).to_have_text(["Settings", "Your company", "Team", "Audit log"])
    expect(menu(page).get_by_role("link")).to_have_count(6)
    form = page.locator("#invite-form")
    form.get_by_label("Email").fill("viewer@acme.example")
    form.get_by_label("Role").select_option("viewer")
    form.get_by_role("button", name="Send invitation").click()
    expect(page.get_by_text("Invitation sent to viewer@acme.example")).to_be_visible()
    screenshot(page, "menu-team.png")
    visit(page, "me")
    expect(page.locator("#section-links nav")).to_have_count(0)
    expect(menu(page).locator("[aria-current]")).to_have_count(0)
    expect(page.locator(".breadcrumb")).to_contain_text("Your account")

    page.context.clear_cookies()
    open_link(page, service.link("viewer@acme.example"))
    visit(page, "settings")
    expect(links(page, "Settings").get_by_role("link")).to_have_text(["Settings", "Your company", "Team"])

    page.context.clear_cookies()
    sign_in(page, service, OWNER)
    expect(menu(page).get_by_role("link").first).to_have_text("Companies")
    expect(menu(page).get_by_role("link").first).to_have_attribute("aria-current", "page")
    expect(menu(page).get_by_role("link")).to_have_count(7)
    expect(page.locator("#section-links nav")).to_have_count(0)
    screenshot(page, "menu-operator.png")
