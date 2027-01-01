"""Signing in, teams and the audit log, in a real browser. Links are printed to the server's log on localhost."""

import re
import time

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, screenshot, serve  # noqa: E402

OWNER = "owner@agency.example"


def settings(public):
    return lambda base_url: {
        "SIGNALOPS_ACCOUNTS": "1", "SIGNALOPS_BASE_URL": base_url, "SIGNALOPS_OWNER_EMAIL": OWNER,
        "SIGNALOPS_EMAIL_CONSOLE": "1", "SIGNALOPS_SMTP_HOST": "", "SIGNALOPS_SIGNUPS": "",
        "SIGNALOPS_PUBLIC": "1" if public else "", "SIGNALOPS_HASH_SALT": "browser-test",
    }


class Site:
    def __init__(self, base_url, database):
        self.base_url, self.log = base_url, database.parent / "server.log"
        self.cookies = {}  # Sessions to reuse: an address may only ask for five links an hour.

    def link(self, email):
        """The newest sign-in link sent to an address."""
        for _ in range(50):
            found = re.findall(rf"Email to {re.escape(email)}:.*?(http\S+/signin#token=[\w-]+)", self.log.read_text(encoding="utf-8"), re.S)
            if found:
                return found[-1]
            time.sleep(0.1)
        raise AssertionError("No link was sent to " + email)


@pytest.fixture(scope="module")
def team_site(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("team"), settings(public=False)):
        yield Site(*found)


@pytest.fixture(scope="module")
def hosted_site(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("hosted"), settings(public=True)):
        yield Site(*found)


@pytest.fixture
def page(team_site):
    yield from browse(team_site.base_url)


@pytest.fixture
def hosted_page(hosted_site):
    yield from browse(hosted_site.base_url)


def open_link(page, link):
    page.goto("about:blank")  # Changing only the fragment would not load the page again.
    page.goto(link)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/app*")
    expect(page.locator("#main")).to_have_attribute("aria-busy", "false")


def sign_in(page, site, email=OWNER):
    if email in site.cookies:
        page.context.add_cookies(site.cookies[email])
        page.goto("/app")
        expect(page.locator("#main")).to_have_attribute("aria-busy", "false")
        return
    page.goto("/signin")
    page.get_by_label("Work email").fill(email)
    page.get_by_role("button", name="Email me a link").click()
    expect(page.get_by_role("heading", name="Check your email")).to_be_visible()
    open_link(page, site.link(email))
    site.cookies[email] = [item for item in page.context.cookies() if item["name"] == "signalops_session"]


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def test_a_signed_out_person_is_asked_to_sign_in(page, team_site):
    page.goto("/app")
    page.wait_for_url("**/signin")
    expect(page.get_by_role("heading", name="Sign in to SignalOps")).to_be_visible()
    screenshot(page, "signin.png")
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    page.set_viewport_size({"width": 1440, "height": 1000})
    sign_in(page, team_site)
    expect(page.locator("#sidebar")).to_contain_text(OWNER)
    assert "token" not in page.url


def test_a_used_link_explains_itself(page, team_site):
    sign_in(page, team_site)
    page.context.clear_cookies()
    page.goto("about:blank")
    page.goto(team_site.link(OWNER))
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_contain_text("already used or has expired")
    expect(page.get_by_label("Work email")).to_be_visible()


def test_an_owner_builds_a_team_and_a_client_can_only_look(page, team_site):
    sign_in(page, team_site)
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("link", name="Team").click()
    form = page.locator("#invite-form")
    form.get_by_label("Email").fill("client@acme.example")
    form.get_by_label("Role").select_option("viewer")
    form.get_by_role("button", name="Send invitation").click()
    expect(page.get_by_text("Invitation sent to client@acme.example")).to_be_visible()
    expect(page.locator("#main")).to_contain_text("client@acme.example")
    screenshot(page, "team.png")
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    screenshot(page, "team-phone.png")
    page.set_viewport_size({"width": 1440, "height": 1000})

    page.context.clear_cookies()
    open_link(page, team_site.link("client@acme.example"))
    expect(page.locator("#sidebar")).to_contain_text("client@acme.example")
    page.get_by_role("link", name="Settings").click()
    expect(page.get_by_role("link", name="Team")).to_be_visible()
    expect(page.get_by_role("link", name="Audit log")).to_have_count(0)
    page.goto("/app#review")
    expect(page.locator("#review-title")).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Approve|Remove line|Undo"))).to_have_count(0)
    expect(page.get_by_role("link", name="Open in Studio")).to_be_visible()
    screenshot(page, "viewer-review.png")
    page.goto("/app#campaigns")
    expect(page.get_by_role("heading", name="Campaigns", level=1)).to_be_visible()
    expect(page.get_by_role("link", name="New campaign")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("Run again|Watch|Add research"))).to_have_count(0)
    page.goto("/app#outreach")
    expect(page.get_by_role("tablist", name="Channels")).to_be_visible()
    expect(page.locator("[contenteditable]")).to_have_count(0)
    page.goto("/app#settings")
    expect(page.get_by_role("button", name="Rename")).to_have_count(0)
    expect(page.get_by_role("button", name="Reset demo")).to_have_count(0)


def test_an_approval_names_the_person_and_reaches_the_audit_log(page, team_site):
    sign_in(page, team_site)
    page.locator("#sidebar").get_by_role("link", name=re.compile(OWNER)).click()
    page.get_by_label("Your name").fill("Asha Rao")
    page.get_by_role("button", name="Save name").click()
    expect(page.locator("#sidebar")).to_contain_text("Asha Rao")
    screenshot(page, "account.png")
    page.goto("/app#review")
    page.get_by_role("button", name="Approve and next").click()
    expect(page.get_by_text(re.compile("^Approved: "))).to_be_visible()
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("link", name="Audit log").click()
    first = page.locator("[data-testid=audit-event]").first
    expect(first).to_contain_text("Asha Rao")
    expect(first).to_contain_text("Approved a draft")
    screenshot(page, "audit.png")
    page.get_by_label("Show").select_option("member")
    expect(page.locator("[data-testid=audit-event]").first).not_to_contain_text("Approved")
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    screenshot(page, "audit-phone.png")


def test_a_client_asks_for_a_change_and_the_owner_resolves_it(page, team_site):
    sign_in(page, team_site)
    client = "reviewer@acme.example"
    page.goto("/app#team")
    page.locator("#invite-form").get_by_label("Email").fill(client)
    page.locator("#invite-form").get_by_label("Role").select_option("viewer")
    page.get_by_role("button", name="Send invitation").click()
    expect(page.get_by_text("Invitation sent to " + client)).to_be_visible()
    page.context.clear_cookies()
    open_link(page, team_site.link(client))
    page.goto("/app#review")
    page.get_by_label("Your feedback").fill("Please say <b>why now</b> earlier.")
    page.get_by_role("button", name="Ask for a change").click()
    note = page.locator("[data-testid=feedback]").first
    expect(note).to_contain_text("Please say <b>why now</b> earlier.")
    expect(note).to_contain_text("Change requested")
    expect(page.get_by_role("button", name="Resolve")).to_have_count(0)
    screenshot(page, "feedback-client.png")

    page.context.clear_cookies()
    sign_in(page, team_site)
    page.goto("/app#review")
    expect(page.locator("nav[aria-label], .queue").filter(has_text="Change asked").first).to_be_visible()
    expect(page.get_by_role("button", name="Approve and next")).to_be_disabled()
    screenshot(page, "feedback-owner.png")
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    page.set_viewport_size({"width": 1440, "height": 1000})
    expect(page.get_by_role("navigation", name="Drafts waiting")).to_contain_text("1 held")  # Not counted as ready.
    page.get_by_role("button", name="Resolve").click()
    expect(page.locator("[data-testid=feedback]").first).to_contain_text("Resolved")
    expect(page.get_by_role("button", name="Approve and next")).to_be_enabled()


def test_an_owner_limits_live_research(page, team_site):
    sign_in(page, team_site)
    page.goto("/app#settings")
    page.get_by_label("Most live runs a month").fill("40")
    page.get_by_role("button", name="Save limit").click()
    expect(page.locator("#main")).to_contain_text("40 left this month")
    screenshot(page, "budget.png")
    page.get_by_label("Most live runs a month").fill("")
    page.get_by_role("button", name="Save limit").click()
    expect(page.locator("#main")).to_contain_text("No monthly limit is set")


def test_an_api_key_is_shown_once(page, team_site):
    sign_in(page, team_site)
    page.goto("/app#team")
    form = page.locator("#key-form")
    form.get_by_label("Name").fill("n8n")
    form.get_by_role("button", name="Make key").click()
    key = page.locator("#new-key")
    expect(key).to_have_value(re.compile(r"^so_[\w-]{40,}$"))
    page.get_by_role("button", name="Done").click()
    expect(page.locator("#new-key")).to_have_count(0)
    expect(page.locator("#main")).to_contain_text("n8n")
    page.get_by_role("button", name="Revoke n8n").click()
    page.get_by_role("button", name="Revoke key").click()
    expect(page.locator("#main")).to_contain_text("No API keys")


def test_signing_out_ends_access(page, team_site):
    sign_in(page, team_site)
    page.goto("/app#me")
    page.get_by_role("button", name="Sign out", exact=True).click()
    page.wait_for_url("**/signin")
    page.goto("/app")
    page.wait_for_url("**/signin")


def test_the_public_demo_offers_sign_in_and_a_new_person_starts_fresh(hosted_page, hosted_site):
    page = hosted_page
    page.goto("/app")
    expect(page.locator(".data-note.public")).to_contain_text("Public demo")
    page.locator("#sidebar").get_by_role("link", name="Sign in").click()
    page.wait_for_url("**/signin")
    expect(page.get_by_role("link", name="Try the demo without an account")).to_be_visible()
    sign_in(page, hosted_site)
    expect(page.get_by_role("heading", name="Find accounts with a reason to talk")).to_be_visible()
    expect(page.locator(".data-note.public")).to_have_count(0)
    page.goto("/app#settings")
    expect(page.locator("#main")).to_contain_text("Integrations are off on this server")
