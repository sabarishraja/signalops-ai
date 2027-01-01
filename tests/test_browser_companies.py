"""A company registers, sets itself up and starts research; the operator watches and can step in. In a real browser."""

import os
from pathlib import Path

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import BROWSER, browse, screenshot, serve  # noqa: E402
from tests.test_browser_accounts import OWNER, Site, no_overflow, open_link, settings, sign_in  # noqa: E402

ANA = "ana@acme.example"


def service_settings(base_url):
    return settings(public=False)(base_url) | {"SIGNALOPS_SIGNUPS": "company", "SIGNALOPS_SUPPORT_EMAIL": "help@signalops.example",
                                                   "SIGNALOPS_TERMS_FILE": str(Path(__file__).with_name("terms.txt")), "SIGNALOPS_MONTHLY_BUDGET": "100"}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("service"), service_settings):
        yield Site(*found)


@pytest.fixture
def page(site):
    yield from browse(site.base_url)


FORM = {"Industry": "Freight software", "Country": "Portugal", "Full name": "Ana Silva", "Job title": "Managing Director"}


def fill_in(page, email, company, website):
    for label, value in (FORM | {"Company name": company, "Company website": website, "Work email": email}).items():
        page.get_by_label(label).fill(value)
    page.get_by_label("Company size").select_option("11-50")
    page.get_by_label("I am allowed to register this company").check()
    page.get_by_label("I accept the terms").check()


def full(page, name):
    """The whole page at both widths, for parts below the first screen."""
    for width, ending in ((1440, ""), (390, "-phone")):
        page.set_viewport_size({"width": width, "height": 1000})
        no_overflow(page)
        if os.getenv("SIGNALOPS_SCREENSHOTS"):
            page.screenshot(path=Path(os.environ["SIGNALOPS_SCREENSHOTS"]) / f"{name}{ending}.png", full_page=True, animations="disabled",
                            style="#toast { visibility: hidden }")
    page.set_viewport_size({"width": 1440, "height": 1000})


def register(page, site, email, company, website):
    page.goto("/")
    page.get_by_role("link", name="Register your company").first.click()
    fill_in(page, email, company, website)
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


def test_the_form_asks_for_everything_and_gives_it_back(page):
    page.goto("/register")
    expect(page.get_by_role("group", name="Your company").get_by_role("textbox")).to_have_count(4)
    person = page.get_by_role("group", name="Responsible person")
    expect(person.get_by_role("textbox")).to_have_count(3)
    fill_in(page, "form@quote.example", 'Quote "<b>&', "quote.example")
    send = page.get_by_role("button", name="Register", exact=True)
    for label in ("Company name", "Company website", "Industry", "Country", "Full name", "Job title", "Work email"):
        field = page.get_by_label(label)
        value = field.input_value()
        field.fill("")
        send.click()
        expect(field).to_be_focused()  # The browser points at the first empty field.
        field.fill(value)
    page.get_by_label("Company size").select_option("")
    send.click()
    expect(page.get_by_label("Company size")).to_be_focused()
    page.get_by_label("Company size").select_option("1001+")
    box = page.get_by_label("I am allowed to register this company")
    box.uncheck()
    send.click()
    expect(box).to_be_focused()
    page.keyboard.press("Space")
    page.get_by_label("Industry").fill("  ")
    send.click()
    expect(page.get_by_role("alert")).to_have_text("Fill in your industry.")
    page.get_by_label("Industry").fill(FORM["Industry"])
    terms = page.get_by_label("I accept the terms")
    terms.uncheck()
    send.click()
    expect(terms).to_be_focused()
    terms.check()
    full(page, "register-form")
    box.focus()
    link = page.get_by_role("link", name="terms", exact=True)
    page.keyboard.press("Tab")
    expect(terms).to_be_focused()
    page.keyboard.press("Tab")
    skips_links = BROWSER == "webkit" and not link.evaluate("link => link === document.activeElement")  # As Safari does by default.
    if not skips_links:
        expect(link).to_be_focused()
        page.keyboard.press("Tab")
    expect(send).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Check your email")).to_be_visible()
    page.get_by_role("button", name="Change the details").click()
    for label, value in (FORM | {"Company name": 'Quote "<b>&', "Company website": "quote.example", "Work email": "form@quote.example"}).items():
        expect(page.get_by_label(label)).to_have_value(value)
    expect(page.get_by_label("Company size")).to_have_value("1001+")
    expect(box).to_be_checked()


def test_an_owner_edits_the_company_details_in_settings(page, site):
    page.context.add_cookies(site.cookies[ANA])
    page.goto("/app#settings")
    form = page.locator("#company-details-form")
    expect(form.get_by_label("Industry")).to_have_value("Freight software")
    expect(form.get_by_label("Company size")).to_have_value("11-50")
    expect(form.get_by_label("Account").locator("option:checked")).to_have_text("Ana Silva (ana@acme.example)")
    form.get_by_label("Industry").fill('Rail <img src=x onerror=alert(1)> "freight"')
    form.get_by_label("Company size").select_option("51-200")
    form.get_by_label("Job title").fill("CEO")
    form.get_by_role("button", name="Save details").press("Enter")
    expect(page.get_by_text("Company details saved.")).to_be_visible()
    expect(form.get_by_label("Industry")).to_have_value('Rail <img src=x onerror=alert(1)> "freight"')
    expect(form.get_by_label("Job title")).to_have_value("CEO")
    full(page, "settings-company")
    if os.getenv("SIGNALOPS_SCREENSHOTS"):
        page.locator(".panel", has=form).screenshot(path=Path(os.environ["SIGNALOPS_SCREENSHOTS"]) / "settings-company-panel.png")
    page.goto("/app#audit")
    event = page.get_by_test_id("audit-event").first
    expect(event).to_contain_text("Changed the company details Industry, size, responsible person")


def test_a_colleague_reads_the_company_details(page, site):
    page.context.add_cookies(site.cookies[ANA])
    page.goto("/app#team")
    page.locator("#invite-form").get_by_label("Email").fill("vi@acme.example")
    page.locator("#invite-form").get_by_label("Role").select_option("viewer")
    page.get_by_role("button", name="Send invitation").click()
    expect(page.locator("#main")).to_contain_text("Waiting to join")
    page.context.clear_cookies()
    open_link(page, site.link("vi@acme.example"))
    page.goto("/app#settings")
    panel = page.locator(".panel").filter(has=page.get_by_role("heading", name="Company details"))
    expect(panel).to_contain_text("CEO")
    expect(panel).to_contain_text("51-200 people")
    expect(panel.locator("input, select, button")).to_have_count(0)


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
    expect(page.get_by_test_id("service-use")).to_contain_text("of 20 live runs")
    expect(page.get_by_test_id("service-cost")).to_contain_text("$0.00 of $100.00")
    expect(page.get_by_test_id("service-health")).to_contain_text("95% within")
    full(page, "companies-health")
    screenshot(page, "operator-companies.png")
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    screenshot(page, "operator-companies-phone.png")
    page.set_viewport_size({"width": 1440, "height": 1000})
    row.get_by_role("link", name="Acme", exact=True).click()
    expect(page.locator("#main")).to_contain_text(ANA)
    expect(page.locator("#main")).not_to_contain_text("target-one")
    details = page.locator(".panel").filter(has=page.get_by_role("heading", name="Company details"))
    for text in ("51-200 people", "Portugal", "Ana Silva", "CEO", 'Rail <img src=x onerror=alert(1)> "freight"'):
        expect(details).to_contain_text(text)
    full(page, "operator-company-details")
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


def panel_shot(page, name, title):
    if os.getenv("SIGNALOPS_SCREENSHOTS"):
        found = page.locator(".panel").filter(has=page.get_by_role("heading", name=title, exact=True))
        found.screenshot(path=Path(os.environ["SIGNALOPS_SCREENSHOTS"]) / f"{name}.png")


def test_the_operator_saves_a_contract_and_the_owner_closes_then_keeps_the_company(page, site):
    page.context.add_cookies(site.cookies[OWNER])
    page.goto("/app#companies")
    page.get_by_role("link", name="Acme", exact=True).click()
    form = page.locator("#contract-form")
    form.get_by_label("Plan").fill("Pilot <b>")
    form.get_by_label("First day").fill("2027-01-01")
    form.get_by_label("Last day").fill("2026-12-01")
    form.get_by_role("button", name="Save contract").click()
    expect(page.locator("#contract-error")).to_contain_text("last day must be after")
    form.get_by_label("Last day").fill("2027-03-31")
    form.get_by_role("button", name="Save contract").click()
    expect(page.locator("#main")).to_contain_text("Saved the contract")
    full(page, "operator-contract")
    page.goto("/app#companies")
    expect(page.get_by_test_id("company-row").filter(has_text="Acme")).to_contain_text("Pilot <b>, to March 31, 2027")
    full(page, "operator-contract-list")

    page.context.clear_cookies()
    page.context.add_cookies(site.cookies[ANA])
    page.goto("/app#settings")
    page.reload()
    expect(page.locator(".panel").filter(has=page.get_by_role("heading", name="Your plan"))).to_contain_text("March 31, 2027")
    leave = page.get_by_test_id("close-company")
    with page.expect_download() as download:
        leave.get_by_role("link", name="Download everything").click()
    assert download.value.suggested_filename == "signalops-acme-company-data.json"
    leave.get_by_role("button", name="Close company").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Type Acme to confirm").fill("Beta")
    dialog.get_by_role("button", name="Close in seven days").click()
    expect(page.locator("#close-company-error")).to_contain_text("Type your company")
    screenshot(page, "close-company-dialog.png")
    dialog.get_by_label("Type Acme to confirm").fill("acme")
    dialog.get_by_role("button", name="Close in seven days").press("Enter")
    expect(leave).to_contain_text("Acme closes on")
    full(page, "settings-closing")
    panel_shot(page, "settings-closing-panel", "Close company")
    page.goto("/app#overview")
    expect(page.get_by_text("Acme closes on")).to_be_visible()
    screenshot(page, "overview-closing.png")
    page.goto("/app#settings")
    page.get_by_role("button", name="Keep company").click()
    expect(page.get_by_role("button", name="Close company")).to_be_visible()
    page.goto("/app#overview")
    expect(page.locator("#main")).to_have_attribute("aria-busy", "false")
    expect(page.get_by_text("Acme closes on")).to_have_count(0)


def test_the_operator_closes_a_company_and_keeps_it(page, site):
    page.context.add_cookies(site.cookies[OWNER])
    page.goto("/app#companies")
    page.get_by_role("link", name="Acme", exact=True).click()
    page.get_by_role("button", name="Close company").click()
    page.get_by_role("dialog").get_by_role("button", name="Close in seven days").click()
    expect(page.get_by_test_id("operator-closing")).to_contain_text("Closes on")
    full(page, "operator-closing")
    page.get_by_role("button", name="Keep company").click()
    expect(page.get_by_role("button", name="Close company")).to_be_visible()
