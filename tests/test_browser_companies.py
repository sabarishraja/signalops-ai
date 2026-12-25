"""A company registers, sets itself up and starts research; the operator watches and can step in. In a real browser."""

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, screenshot, serve  # noqa: E402
from tests.test_browser_accounts import OWNER, Site, no_overflow, open_link, settings, sign_in  # noqa: E402

ANA = "ana@acme.example"


def service_settings(base_url):
    return settings(public=False)(base_url) | {"SIGNALOPS_SIGNUPS": "company", "SIGNALOPS_SUPPORT_EMAIL": "help@signalops.example"}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("service"), service_settings):
        yield Site(*found)


@pytest.fixture
def page(site):
    yield from browse(site.base_url)


def register(page, site, email, company, website):
    page.goto("/")
    page.get_by_role("link", name="Register your company").first.click()
    page.get_by_label("Company name").fill(company)
    page.get_by_label("Company website").fill(website)
    page.get_by_label("Your name").fill("Ana Silva")
    page.get_by_label("Work email").fill(email)
    screenshot(page, "register.png")
    page.get_by_role("button", name="Register", exact=True).click()
    expect(page.get_by_role("heading", name="Check your email")).to_be_visible()
    open_link(page, site.link(email))
    site.cookies[email] = [item for item in page.context.cookies() if item["name"] == "signalops_session"]


def test_a_company_registers_sets_up_and_starts_research(page, site):
    register(page, site, ANA, "Acme", "acme.example")
    expect(page.get_by_role("heading", name="Tell the agents what you sell")).to_be_visible()
    screenshot(page, "setup-product.png")
    expect(page.locator("body")).not_to_contain_text("sample")
    expect(page.locator("body")).not_to_contain_text("Portfolio project")
    expect(page.get_by_label("Company name")).to_have_value("Acme")
    page.get_by_label("Product name").fill("Acme <Gateway>")
    page.get_by_label("What it does").fill("Tools for platform teams.")
    page.get_by_label("The problem it solves").fill("Teams lose track of who can call which API.")
    page.get_by_label("How it helps").fill("One place to see and control API access.")
    page.get_by_label("Who usually buys it").fill("Head of Platform")
    page.get_by_role("button", name="Save and continue").click()
    expect(page.locator(".form-error")).to_contain_text("Choose at least one signal")
    page.get_by_label("API platform expansion").check()
    page.get_by_role("button", name="Save and continue").click()

    expect(page.get_by_role("heading", name="Who should the agents research?")).to_be_visible()
    page.reload()  # Leaving half way loses nothing.
    expect(page.get_by_role("heading", name="Who should the agents research?")).to_be_visible()
    screenshot(page, "setup-targets.png")
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.get_by_label("Companies to research").fill("https://127.0.0.1/internal")
    page.get_by_role("button", name="Start research").click()
    expect(page.locator("#targets-error")).not_to_be_empty()
    page.get_by_label("Companies to research").fill("target-one.invalid.example")
    page.get_by_role("button", name="Start research").click()
    expect(page.get_by_role("heading", name="Campaigns", exact=True)).to_be_visible()
    expect(page.get_by_test_id("campaign")).to_contain_text("Live research")
    page.goto("/app#monitoring")
    expect(page.locator("#main")).to_contain_text("Weekly")


def test_customers_are_not_offered_the_demo(page, site):
    page.context.add_cookies(site.cookies[ANA])
    page.goto("/app#campaigns/new")
    expect(page.get_by_role("heading", name="New campaign")).to_be_visible()
    expect(page.locator("#main")).not_to_contain_text("Sample companies")
    expect(page.locator("#campaign-seller option")).to_have_count(1)
    page.goto("/app#company")
    expect(page.get_by_test_id("seller-profile")).to_contain_text("Acme <Gateway>")
    screenshot(page, "company-profile.png")
    page.goto("/app#settings")
    expect(page.locator("#main")).to_contain_text("of 25 live runs")
    expect(page.locator("#main")).not_to_contain_text("SIGNALOPS_")
    expect(page.get_by_role("button", name="Delete workspace")).to_have_count(0)  # The server would refuse.
    screenshot(page, "company-settings.png")


def test_the_operator_opens_on_the_companies_and_can_suspend_one(page, site):
    sign_in(page, site, OWNER)
    expect(page.get_by_role("heading", name="Companies", exact=True)).to_be_visible()
    row = page.get_by_test_id("company-row").filter(has_text="Acme")
    expect(row).to_contain_text("Researching")
    expect(page.get_by_test_id("service-use")).to_contain_text("of 100 live runs")
    screenshot(page, "operator-companies.png")
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    screenshot(page, "operator-companies-phone.png")
    page.set_viewport_size({"width": 1440, "height": 1000})
    row.get_by_role("link", name="Acme", exact=True).click()
    expect(page.locator("#main")).to_contain_text(ANA)
    expect(page.locator("#main")).not_to_contain_text("target-one")
    page.get_by_label("Live runs a month").fill("60")
    page.get_by_role("button", name="Save limit").click()
    expect(page.locator("#main")).to_contain_text("From 25 to 60 live runs a month")
    page.get_by_role("button", name="Suspend company").click()
    page.get_by_role("dialog").get_by_role("button", name="Suspend").click()
    expect(page.locator("#main")).to_contain_text("Suspended")
    screenshot(page, "operator-company.png")

    page.context.clear_cookies()
    page.context.add_cookies(site.cookies[ANA])
    page.goto("/app#overview")
    page.reload()
    expect(page.get_by_role("heading", name="Access for Acme is paused")).to_be_visible()
    expect(page.locator("#main")).to_contain_text("help@signalops.example")
    screenshot(page, "suspended.png")

    page.context.clear_cookies()
    page.context.add_cookies(site.cookies[OWNER])
    page.goto("/app#companies")
    page.reload()
    page.get_by_role("link", name="Acme", exact=True).click()
    page.get_by_role("button", name="Reactivate company").click()
    expect(page.get_by_role("button", name="Suspend company")).to_be_visible()


def test_customers_cannot_open_the_console(page, site):
    page.context.add_cookies(site.cookies[ANA])
    page.goto("/app#companies")
    expect(page.locator("#main")).to_have_attribute("aria-busy", "false")
    expect(page.get_by_role("heading", name="Companies", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Companies")).to_have_count(0)
